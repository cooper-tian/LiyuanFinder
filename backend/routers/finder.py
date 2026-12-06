"""API for natural intake, campus-aware search tasks, and the classroom case."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from common import BusinessError

from ..deps import get_or_create_sid, require_auth
from ..services import finder_providers as cloud
from ..services.finder_geo import CENTRES, GeoPoint, search_pois
from ..services import finder_store as store
from ..services.finder_domain import (
    DEMO_TEXT,
    MAX_AUDIO_DATA,
    MAX_IMAGE_DATA,
    Draft,
    category_names,
    clean_audio,
    clean_image,
    demo_find,
    demo_photo,
    draft_from_text,
    graph_route,
    places,
)

router = APIRouter(prefix="/finder", tags=["finder"], dependencies=[Depends(require_auth)])
ATTRIBUTE_LABELS = {"title": "名称", "category": "类别", "color": "颜色", "brand": "品牌"}


class Mode(BaseModel):
    demo: bool = False


class Intake(Mode):
    text: str = Field(default="", max_length=2000)
    kind: Literal["lost", "found"]
    image: str = Field(default="", max_length=MAX_IMAGE_DATA)
    audio: str = Field(default="", max_length=MAX_AUDIO_DATA)
    allow_cloud: bool = False


class Confirmation(Mode):
    draft: Draft
    text: str = Field(default="", max_length=2000)
    image: str = Field(default="", max_length=MAX_IMAGE_DATA)
    extract_id: str = Field(default="", max_length=32)
    allow_cloud: bool = False


class WalkingRequest(BaseModel):
    points: list[GeoPoint] = Field(min_length=2, max_length=8)


class Claim(Mode):
    found_id: str = Field(min_length=1, max_length=100)
    answer: str = Field(min_length=1, max_length=500)


def _demo_available(demo: bool) -> None:
    if demo and not cloud.enabled("LIYUAN_FINDER_DEMO"):
        raise HTTPException(status_code=403, detail={
            "code": "finder_demo_disabled", "message": "此部署未开启课堂演示。",
        })


@router.get("/config")
def finder_config(request: Request, response: Response) -> dict:
    get_or_create_sid(request, response)
    demo_enabled = cloud.enabled("LIYUAN_FINDER_DEMO")
    return {
        "demo_enabled": demo_enabled, "demo_text": DEMO_TEXT if demo_enabled else "",
        "vision_enabled": cloud.cloud_enabled(), "asr_enabled": cloud.cloud_enabled(),
        "embeddings_enabled": cloud.cloud_enabled(), "amap_enabled": cloud.amap_enabled(),
        "amap_js_key": cloud.amap_web_key(), "map_centres": CENTRES,
        "asr_model": cloud.ASR_MODEL, "vision_model": cloud.VISION_MODEL,
        "embedding_model": cloud.VECTOR_MODEL,
    }


@router.get("/locations")
def locations() -> dict:
    return {
        "places": list(places().values()), "categories": category_names(),
        "source": "本地校园地点图，交互点为示意布局，坐标不能用于导航。", "crs": "schematic",
    }


def _place(key: str) -> dict:
    place = places().get(key)
    if not place:
        raise BusinessError("not_found", "校园地点不在当前知识库中。")
    return place


@router.get("/map/search")
def map_search(campus: Literal["粤海校区", "丽湖校区"], q: str = Query(min_length=1, max_length=60)) -> dict:
    keyword = q.strip()
    if not keyword:
        return {"points": []}
    # Expand an exact known alias. Preserve partial and third-party searches.
    provider_names = {"汇典楼": "北馆", "汇智楼": "南馆", "启明楼": "中央图书馆"}
    names = {place["name"] for place in places().values() if place["campus"] == campus
             and (keyword == place["name"] or keyword in place["aliases"])}
    generic = {"图书馆", "食堂", "餐厅", "宿舍", "教学楼"}
    canonical = next(iter(names)) if len(names) == 1 and keyword not in generic else keyword
    term = provider_names.get(canonical, canonical)
    try:
        hits = search_pois(campus, term)
        if not hits and term != keyword:
            hits = search_pois(campus, keyword)
        return {"points": hits}
    except cloud.ProviderUnavailable as exc:
        raise HTTPException(502, detail={"code": "map_search_failed", "message": str(exc)}) from exc


@router.post("/map/walking")
def map_walking(body: WalkingRequest) -> dict:
    if len({point.campus for point in body.points}) != 1:
        raise BusinessError("invalid_location", "步行路线请选择同一校区的途经点。")
    distance = 0.0
    polyline = []
    try:
        for point, next_point in zip(body.points, body.points[1:]):
            origin = f"{point.lng:.6f},{point.lat:.6f}"
            end = f"{next_point.lng:.6f},{next_point.lat:.6f}"
            if origin == end:
                continue
            path = cloud.walking_route(origin, end)
            if not path or not path["polyline"]:
                raise cloud.ProviderUnavailable("高德没有返回该路段的步行几何。")
            distance += path["distance_m"]
            polyline.extend(path["polyline"])
    except cloud.ProviderUnavailable as exc:
        raise HTTPException(502, detail={"code": "map_walking_failed", "message": str(exc)}) from exc
    return {"source": "高德步行路径规划", "crs": "GCJ-02", "distance_m": distance, "polyline": polyline}


@router.get("/poi")
def poi(place_id: str = Query(max_length=40)) -> dict:
    place = _place(place_id)
    match = None
    if cloud.amap_enabled():
        try:
            match = cloud.campus_poi(place["name"], place["campus"])
        except cloud.ProviderUnavailable:
            pass
    return {
        "place": place, "poi": match,
        "source": match["source"] if match else "本地校园地点库；未查证高德坐标。",
    }


@router.get("/route")
def route(from_id: str = Query(max_length=40), to_id: str = Query(max_length=40), live: bool = False) -> dict:
    start, end = _place(from_id), _place(to_id)
    if start["campus"] != end["campus"]:
        return {"source": "本地校园图；不计算跨校园路线。", "distance_m": None, "estimated": False, "path": []}
    if live and cloud.amap_enabled() and from_id != to_id:
        try:
            left = cloud.campus_poi(start["name"], start["campus"])
            right = cloud.campus_poi(end["name"], end["campus"])
            if left and right:
                external = cloud.walking_route(left["coordinate"], right["coordinate"])
                if external:
                    return {**external, "path": [start["name"], end["name"]]}
        except cloud.ProviderUnavailable:
            pass
    result = graph_route(start["name"], end["name"], start["campus"])
    estimated = bool(result.get("estimated"))
    return {
        "source": "本地校园知识图（估算）" if estimated else "本地校园知识图",
        "estimated": estimated, "distance_m": result["distance_m"],
        "path": result.get("path") or [], "crs": "schematic",
    }


@router.post("/extract")
def extract(body: Intake, request: Request, response: Response) -> dict:
    _demo_available(body.demo)
    owner = get_or_create_sid(request, response)
    text = body.text.strip()
    image, audio = clean_image(body.image), clean_audio(body.audio)
    if not (text or image or audio):
        raise BusinessError("missing_description", "请输入描述、照片或录音。")
    uses_cloud = body.allow_cloud and not body.demo and cloud.cloud_enabled()
    sources, notes = [], []
    transcript = ""
    audio_status = "not_requested"
    vision_status = "not_requested"
    if audio:
        if uses_cloud:
            try:
                transcript = cloud.transcribe(audio)
                audio_status = "success"
                sources.append(cloud.ASR_MODEL)
            except cloud.ProviderUnavailable as exc:
                audio_status = "failed"
                notes.append(f"录音上传成功，百炼转写失败：{exc}。可重试或手工填写。")
        else:
            audio_status = "disabled"
            notes.append("录音已接收。请授权百炼转写，或手工填写文字。")
        if transcript and text:
            notes.append("草稿优先保留文字输入，录音转写可供对照。")
    description = text or transcript
    draft = draft_from_text(description, body.kind, body.demo).model_dump()
    model_inferences = {}
    local_photo_note = "照片已接收，视觉理解未启用，请填写能观察到的特征。"
    if (image or text) and uses_cloud:
        try:
            model_inferences = cloud.extract_attributes(description, image, category_names())
            already_present = []
            for key, value in model_inferences.items():
                maximum = Draft.model_fields[key].metadata
                limit = next((constraint.max_length for constraint in maximum if hasattr(constraint, "max_length")), 100)
                if key == "category" and value not in category_names():
                    continue
                if draft.get(key):
                    if key != "description" and draft[key].casefold() != value.casefold():
                        already_present.append(f"{ATTRIBUTE_LABELS[key]}（{value[:limit]}）")
                else:
                    draft[key] = value[:limit]
            if already_present:
                notes.append("模型另有推断，草稿保留现有字段。" + "、".join(already_present))
            if not model_inferences:
                raise cloud.ProviderUnavailable("没有识别到可用物品属性")
            vision_status = "success"
            sources.append(cloud.VISION_MODEL)
        except cloud.ProviderUnavailable as exc:
            vision_status = "fallback"
            notes.append(f"百炼整理失败：{exc}。草稿已使用本地规则。")
    elif image:
        vision_status = "disabled"
        notes.append(local_photo_note)
    if body.demo:
        sources.insert(0, "课堂预设与本地规则" if description == DEMO_TEXT else "课堂本地规则")
    else:
        sources.insert(0, "本地规则")
    if body.kind == "lost" and not draft["place_ids"] and description:
        notes.append("地点未唯一解析，请在校园地图上选择。")
    result = {
        "draft": draft, "source": " · ".join(sources), "transcript": transcript,
        "notes": notes, "audio_status": audio_status, "vision_status": vision_status,
    }
    extraction = {**result, "raw_text": text, "model_inferences": model_inferences}
    return {**result, "extract_id": store.save_extraction(owner, body.demo, extraction)}


def _prepare(body: Confirmation) -> tuple[dict, str, dict, bool]:
    draft = body.draft.model_dump()
    if body.demo and draft["geo_points"]:
        raise BusinessError("invalid_location", "课堂离线演示只接受示意地点。")
    if not draft["title"] or not draft["category"]:
        raise BusinessError("missing_description", "请确认物品名称与类别后再发布。")
    if draft["category"] not in category_names():
        raise BusinessError("invalid_category", "请选择已登记的物品类别。")
    image = clean_image(body.image)
    wants_cloud = body.allow_cloud and not body.demo and cloud.cloud_enabled()
    if wants_cloud:
        try:
            vectors = cloud.embed(" ".join(filter(None, (
                draft["title"], draft["category"], draft["color"], draft["brand"], draft["description"],
            ))), image)
            return draft, image, vectors, not bool(vectors)
        except cloud.ProviderUnavailable:
            return draft, image, {}, True
    return draft, image, {}, False


@router.post("/tasks")
def create_task(body: Confirmation, request: Request, response: Response) -> dict:
    _demo_available(body.demo)
    owner = get_or_create_sid(request, response)
    draft, image, vectors, fallback = _prepare(body)
    task = store.create_task(owner, body.demo, draft, body.text.strip(), image, vectors, body.extract_id)
    return {"task": task, "matching_fallback": fallback, "embedding_model": vectors.get("model")}


@router.get("/tasks")
def list_tasks(request: Request, response: Response, demo: bool = False) -> dict:
    _demo_available(demo)
    return {"tasks": store.tasks(get_or_create_sid(request, response), demo)}


@router.get("/board")
def public_board(
    kind: Literal["lost", "found"] = "found",
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=12, ge=1, le=30),
) -> dict:
    return store.board(kind, offset, limit)


@router.get("/tasks/{task_id}/comparisons")
def compare_found(
    task_id: str, request: Request, response: Response, demo: bool = False,
    offset: int = Query(default=0, ge=0), limit: int = Query(default=12, ge=1, le=30),
) -> dict:
    _demo_available(demo)
    return store.comparisons(get_or_create_sid(request, response), demo, task_id, offset, limit)


@router.get("/notifications")
def list_notifications(request: Request, response: Response, demo: bool = False) -> dict:
    _demo_available(demo)
    return {"notifications": store.notifications(get_or_create_sid(request, response), demo)}


@router.get("/found")
def list_own_found(request: Request, response: Response, demo: bool = False) -> dict:
    _demo_available(demo)
    return {"records": store.own_found(get_or_create_sid(request, response), demo)}


@router.post("/found")
def publish_found(body: Confirmation, request: Request, response: Response) -> dict:
    _demo_available(body.demo)
    if body.draft.spatial_type != "point":
        raise BusinessError("invalid_location", "拾物登记使用单一拾取地点。")
    owner = get_or_create_sid(request, response)
    draft, image, vectors, fallback = _prepare(body)
    result = store.register_found(owner, body.demo, draft, body.text.strip(), image, vectors, body.extract_id)
    return {**result, "matching_fallback": fallback, "embedding_model": vectors.get("model")}


@router.post("/tasks/{task_id}/close")
def close_task(task_id: str, body: Mode, request: Request, response: Response) -> dict:
    _demo_available(body.demo)
    return {"task": store.close(get_or_create_sid(request, response), body.demo, task_id)}


@router.post("/tasks/{task_id}/claim")
def submit_claim(task_id: str, body: Claim, request: Request, response: Response) -> dict:
    _demo_available(body.demo)
    answer = body.answer.strip()
    if not answer:
        raise BusinessError("missing_answers", "请填写物品特征。")
    owner = get_or_create_sid(request, response)
    return store.submit_claim(owner, body.demo, task_id, body.found_id, answer)


@router.post("/demo/reset")
def reset(request: Request, response: Response) -> dict:
    _demo_available(True)
    store.reset_demo(get_or_create_sid(request, response))
    return {"ok": True}


@router.post("/demo/found")
def publish_demo_found(request: Request, response: Response) -> dict:
    _demo_available(True)
    owner = get_or_create_sid(request, response)
    draft = demo_find().model_dump()
    return store.register_found(owner, True, draft, draft["description"], demo_photo(), {}, sample=True)
