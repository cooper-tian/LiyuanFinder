"""口令门禁与系统元信息引导接口。"""
from __future__ import annotations

import hmac
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from common import load_campus_knowledge, load_category_knowledge

from ..config import get_access_password, get_data_mode, is_access_required
from ..deps import (
    clear_auth_cookie,
    get_or_create_sid,
    is_authenticated,
    require_auth,
    set_auth_cookie,
)
from ..schemas import LoginRequest

router = APIRouter(tags=["auth & meta"])


def _model_capabilities() -> dict:
    try:
        import llm as _llm

        llm_configured = bool(_llm.llm_configured())
        llm_model = _llm._model() or ""
    except Exception:  # noqa: BLE001
        llm_configured = False
        llm_model = ""

    try:
        from text_embedding import embedding_status

        emb_info = embedding_status()
    except Exception:  # noqa: BLE001
        emb_info = {"embedding_available": False, "method": "fallback_char_similarity"}

    try:
        import image_matching as _img

        clip_info = _img.backend_status()
    except Exception:  # noqa: BLE001
        clip_info = {"available": False, "model": "openai/clip-vit-base-patch32"}

    return {
        "llm": {"configured": llm_configured, "model": llm_model},
        "embedding": emb_info,
        "clip": clip_info,
    }


@router.get("/auth/status")
def auth_status(request: Request, response: Response) -> dict:
    get_or_create_sid(request, response)
    return {
        "access_required": is_access_required(),
        "authenticated": is_authenticated(request),
        "data_mode": get_data_mode(),
    }


@router.post("/auth/login")
def auth_login(body: LoginRequest, request: Request, response: Response) -> dict:
    get_or_create_sid(request, response)
    if not is_access_required():
        return {"authenticated": True, "access_required": False}
    expected = get_access_password()
    if not hmac.compare_digest(body.password.strip(), expected):
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_password", "message": "测试口令错误，请重试。"},
        )
    set_auth_cookie(response)
    return {"authenticated": True, "access_required": True}


@router.post("/auth/logout")
def auth_logout(response: Response) -> dict:
    clear_auth_cookie(response)
    return {"authenticated": False}


@router.get("/meta/bootstrap", dependencies=[Depends(require_auth)])
def meta_bootstrap(request: Request, response: Response) -> dict:
    get_or_create_sid(request, response)
    cat_kb = load_category_knowledge()
    campus_kb = load_campus_knowledge()
    return {
        "data_mode": get_data_mode(),
        "categories": [g["name"] for g in cat_kb.get("categories", [])],
        "campuses": list(campus_kb.get("campus_names", {}).values()),
        "capabilities": _model_capabilities(),
    }
