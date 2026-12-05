"""图片安全上传与 WebP 缩略图流接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile

from ..deps import require_auth
from ..services.media_service import MAX_IMAGE_BYTES, load_media_bytes, save_uploaded_image

router = APIRouter(prefix="/media", tags=["media"])


@router.post("/upload", dependencies=[Depends(require_auth)])
async def upload_media(file: UploadFile = File(...)) -> dict:
    content = await file.read(MAX_IMAGE_BYTES + 1)
    rel_path = save_uploaded_image(file.filename or "upload.jpg", content)
    return {
        "image_path": rel_path,
        "url": f"/api/media/{rel_path}",
        "thumb_url": f"/api/media/{rel_path}?w=480",
    }


@router.get("/{filepath:path}", dependencies=[Depends(require_auth)])
def serve_media(
    filepath: str,
    request: Request,
    w: int | None = Query(default=None, ge=64, le=1920),
) -> Response:
    data, media_type, etag = load_media_bytes(filepath, width=w)
    if request.headers.get("if-none-match") == etag:
        return Response(
            status_code=304,
            headers={
                "ETag": etag,
                "Cache-Control": "private, no-store",
            },
        )
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "ETag": etag,
            "Cache-Control": "private, no-store",
        },
    )
