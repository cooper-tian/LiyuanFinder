"""后端配置与既有业务脚本路径挂载。"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = BASE_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except Exception:  # noqa: BLE001
    pass

FRONTEND_DIST_DIR = BASE_DIR / "frontend" / "dist"
CACHE_DIR = BASE_DIR / ".cache"
THUMB_CACHE_DIR = CACHE_DIR / "thumbs"
WEB_SESSION_DB_PATH = CACHE_DIR / "web_sessions.db"

_PLACEHOLDER_PASSWORDS = {"", "change_me", "your_password_here"}


def get_data_mode() -> str:
    mode = os.environ.get("LIYUAN_DATA_MODE", "formal").strip()
    return mode if mode in {"formal", "test"} else "formal"


def get_access_password() -> str:
    return os.environ.get("APP_ACCESS_PASSWORD", "").strip()


def is_access_required() -> bool:
    return get_access_password() not in _PLACEHOLDER_PASSWORDS


def public_https_enabled() -> bool:
    return os.environ.get("APP_PUBLIC_HTTPS", "").strip().lower() in {"1", "true", "yes", "on"}


def validate_public_https() -> None:
    if not public_https_enabled():
        return
    password = get_access_password()
    secret = os.environ.get("APP_SESSION_SECRET", "").strip()
    if not is_access_required() or len(password) < 16:
        raise RuntimeError("APP_PUBLIC_HTTPS requires APP_ACCESS_PASSWORD of at least 16 characters.")
    if len(secret) < 32 or secret == password:
        raise RuntimeError("APP_PUBLIC_HTTPS requires a separate random APP_SESSION_SECRET of at least 32 characters.")


def get_session_secret() -> bytes:
    raw = os.environ.get("APP_SESSION_SECRET", "").strip()
    if not raw:
        raw = f"liyuan-finder::{get_access_password()}::{BASE_DIR}"
    return hashlib.sha256(raw.encode("utf-8")).digest()
