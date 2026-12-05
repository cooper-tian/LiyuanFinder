"""安全图片上传与 WebP 缩略图缓存服务。"""
from __future__ import annotations

import hashlib
import io
import mimetypes
import re
from pathlib import Path
from PIL import Image

from common import BusinessError

from ..config import BASE_DIR, THUMB_CACHE_DIR

ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
ALLOWED_MEDIA_ROOTS = ("images", "assets")


def save_uploaded_image(filename: str, content: bytes) -> str:
    """校验并以内容哈希保存真实上传图片，返回项目内相对路径。"""
    if not content:
        raise BusinessError("empty_image", "上传的图片文件为空")
    if len(content) > MAX_IMAGE_BYTES:
        raise BusinessError("image_too_large", "图片大小不能超过 10MB")

    suffix = Path(filename or "upload.jpg").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise BusinessError("invalid_image_type", "仅支持 JPG、JPEG、PNG、WebP 格式图片")

    try:
        with Image.open(io.BytesIO(content)) as img:
            img.verify()
    except Exception as exc:  # noqa: BLE001
        raise BusinessError("invalid_image_file", "无法解析图片文件，请上传有效实物照片") from exc

    safe_stem = re.sub(r"[^0-9A-Za-z_-]+", "-", Path(filename or "item").stem).strip("-") or "item"
    digest = hashlib.sha256(content).hexdigest()[:12]
    images_dir = BASE_DIR / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    destination = images_dir / f"{safe_stem[:48]}-{digest}{suffix}"
    if not destination.exists():
        destination.write_bytes(content)
    return destination.relative_to(BASE_DIR).as_posix()


def resolve_media_file(rel_path: str) -> Path:
    """仅允许读取项目内 images/ 与 assets/ 目录下的合法图片。"""
    cleaned = str(rel_path or "").strip().lstrip("/")
    if not cleaned:
        raise BusinessError("media_not_found", "图片路径不能为空")
    top = cleaned.split("/", 1)[0]
    if top not in ALLOWED_MEDIA_ROOTS:
        raise BusinessError("forbidden_media_path", "不允许访问该目录")
    try:
        resolved = (BASE_DIR / cleaned).resolve()
        resolved.relative_to(BASE_DIR.resolve())
    except ValueError as exc:
        raise BusinessError("path_outside_project", "非法图片路径") from exc
    if not resolved.is_file() or resolved.suffix.lower() not in ALLOWED_SUFFIXES:
        raise BusinessError("media_not_found", "图片不存在")
    return resolved


def load_media_bytes(rel_path: str, width: int | None = None) -> tuple[bytes, str, str]:
    """返回图片字节、Content-Type 与 ETag；指定 width 时输出并缓存 WebP 缩略图。"""
    path = resolve_media_file(rel_path)
    stat = path.stat()
    clamped_w = max(64, min(int(width), 1920)) if width else None
    key_raw = f"{path.relative_to(BASE_DIR).as_posix()}:{stat.st_mtime_ns}:{stat.st_size}:{clamped_w or 'orig'}"
    etag = f'"{hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:20]}"'

    if clamped_w is None:
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return path.read_bytes(), mime, etag

    THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = THUMB_CACHE_DIR / f"{etag.strip(chr(34))}.webp"
    if cache_file.is_file():
        return cache_file.read_bytes(), "image/webp", etag

    with Image.open(path) as img:
        if img.mode not in {"RGB", "RGBA"}:
            img = img.convert("RGB")
        if img.width > clamped_w:
            ratio = clamped_w / float(img.width)
            target_h = max(1, int(img.height * ratio))
            img = img.resize((clamped_w, target_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="WEBP", quality=82, method=4)
        data = buf.getvalue()
    try:
        cache_file.write_bytes(data)
    except OSError:
        pass
    return data, "image/webp", etag
