"""Cookie 会话与口令门禁依赖。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from fastapi import HTTPException, Request, Response

from .config import get_access_password, get_session_secret, is_access_required, public_https_enabled

SID_COOKIE = "liyuan_sid"
AUTH_COOKIE = "liyuan_auth"
COOKIE_MAX_AGE = 60 * 60 * 24 * 7  # 7 天


def _sign(value: str) -> str:
    sig = hmac.new(get_session_secret(), value.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{value}.{sig}"


def _verify(token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    value, sig = token.rsplit(".", 1)
    expected = hmac.new(get_session_secret(), value.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    if hmac.compare_digest(sig, expected):
        return value
    return None


def get_or_create_sid(request: Request, response: Response) -> str:
    """获取或签发浏览器会话 ID，用于隔离个人认领记录与 Agent 待确认动作。"""
    existing = _verify(request.cookies.get(SID_COOKIE))
    if existing:
        return existing
    sid = secrets.token_hex(16)
    response.set_cookie(
        key=SID_COOKIE,
        value=_sign(sid),
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=public_https_enabled(),
        samesite="lax",
        path="/",
    )
    return sid


def is_authenticated(request: Request) -> bool:
    if not is_access_required():
        return True
    verified = _verify(request.cookies.get(AUTH_COOKIE))
    if not verified:
        return False
    expected_fp = hashlib.sha256(get_access_password().encode("utf-8")).hexdigest()[:16]
    return hmac.compare_digest(verified, expected_fp)


def set_auth_cookie(response: Response) -> None:
    fp = hashlib.sha256(get_access_password().encode("utf-8")).hexdigest()[:16]
    response.set_cookie(
        key=AUTH_COOKIE,
        value=_sign(fp),
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=public_https_enabled(),
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(key=AUTH_COOKIE, path="/", secure=public_https_enabled(), httponly=True)


def require_auth(request: Request) -> None:
    if not is_authenticated(request):
        raise HTTPException(
            status_code=401,
            detail={"code": "unauthorized", "message": "请先输入测试口令完成访问验证。"},
        )
