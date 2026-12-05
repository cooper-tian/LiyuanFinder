"""Same-origin proxy for the small subset of AMap JS SDK requests used by the app."""
from __future__ import annotations

import os
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request as UpstreamRequest, build_opener

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..deps import require_auth
from ..services.finder_providers import ProviderUnavailable, _NoRedirect, amap_web_key, check_call_budget

router = APIRouter(dependencies=[Depends(require_auth)])

# Business search/routing uses the separate server REST key. These SDK paths are
# scoped to rendering/authentication; this route is neither a general URL proxy
# nor a way to forward arbitrary Web Service calls.
_ALLOWED = {
    "v4/map/styles": "https://webapi.amap.com",
    "v3/log/init": "https://restapi.amap.com",
    "v3/iasdkauth": "https://restapi.amap.com",
    "v3/config/district": "https://restapi.amap.com",
}


@router.get("/_AMapService/{path:path}", include_in_schema=False)
def js_service(path: str, request: Request) -> Response:
    host = _ALLOWED.get(path)
    if not host:
        raise HTTPException(404, "SDK 服务路径不可用")
    key = amap_web_key()
    if not key:
        raise HTTPException(503, "高德 JS 服务未配置")
    if len(request.url.query) > 4096:
        raise HTTPException(400, "SDK 参数过长")
    params = [(name, value) for name, value in request.query_params.multi_items()
              if name.lower() not in {"key", "jscode", "callback", "jsonp"}]
    params.extend([("key", key), ("jscode", os.environ["AMAP_JS_SECURITY_CODE"].strip())])
    headers = {"Accept": "*/*"}
    referer = request.headers.get("referer")
    if referer:
        headers["Referer"] = referer
    try:
        check_call_budget("高德", "FINDER_AMAP_CALLS_PER_MINUTE")
    except ProviderUnavailable as exc:
        raise HTTPException(429, str(exc), headers={"Retry-After": "60"}) from exc
    target = UpstreamRequest(f"{host}/{path}?{urlencode(params)}", headers=headers)
    try:
        with build_opener(_NoRedirect()).open(target, timeout=8) as upstream:
            body = upstream.read(4_000_001)
        if len(body) <= 4_000_000:
            # The default map only needs JSON/opaque data from the SDK proxy.
            return Response(body, media_type="application/octet-stream", headers={
                "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
            })
    except (URLError, OSError):
        pass
    raise HTTPException(502, "高德 SDK 服务暂不可用")
