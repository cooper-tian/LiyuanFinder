"""首页汇总、物品查询与失物/拾物登记路由。"""
from __future__ import annotations

from typing import Literal
import re
from fastapi import APIRouter, Depends, Query

import llm
from common import (
    BusinessError,
    data_path,
    ensure_list,
    get_record,
    load_json,
    normalize_text,
    public_item,
)
from register_found import register_found
from register_lost import register_lost
from search_items import search_items

from ..config import get_data_mode
from ..deps import require_auth
from ..schemas import RegisterItemRequest
from ..services.session_store import get_cached_translation, save_cached_translation

router = APIRouter(prefix="/items", tags=["items"], dependencies=[Depends(require_auth)])


def _decorate_item(record: dict) -> dict:
    """保证对外返回仅包含公开脱敏字段，并附带缩略图 URL。"""
    pub = public_item(record)
    img = str(pub.get("image_path") or "").strip()
    if img:
        pub["thumb_url"] = f"/api/media/{img}?w=480"
        pub["image_url"] = f"/api/media/{img}?w=1200"
    else:
        pub["thumb_url"] = ""
        pub["image_url"] = ""
    return pub


def _verification_input_problems(question: str, answer: str, public_text: str) -> list[str]:
    question_text = str(question or "").strip()
    answer_text = str(answer or "").strip()
    problems = []
    normalized_question = normalize_text(question_text)
    normalized_answer = normalize_text(answer_text)
    if any(marker in normalized_question for marker in ("是不是", "是否", "有没有", "有无")) or question_text.rstrip("？?").endswith("吗"):
        problems.append("问题不能是只能回答“是/否”的问法，请询问具体且未公开的细节")
    if normalized_answer in {"是", "否", "有", "没有", "无", "对", "错", "yes", "no"}:
        problems.append("答案不能只是“是/否/有/没有”，这类答案无法区分认领人")
    if len(normalized_answer) >= 2 and normalized_answer in normalize_text(public_text):
        problems.append("答案已经出现在上方公开描述中，任何人都能看到，请更换未公开特征")
    return problems


@router.get("/summary")
def items_summary() -> dict:
    mode = get_data_mode()
    lost = ensure_list(load_json(data_path("lost_items.json", mode), []), "lost_items.json")
    found = ensure_list(load_json(data_path("found_items.json", mode), []), "found_items.json")
    claims = ensure_list(load_json(data_path("claims.json", mode), []), "claims.json")
    open_found = [r for r in found if r.get("status") == "open"]
    returned_found = [r for r in found if r.get("status") == "returned"]
    return {
        "open_found_count": len(open_found),
        "returned_count": len(returned_found),
        "lost_count": len(lost),
        "found_count": len(found),
        "total_service_records": len(lost) + len(found) + len(claims),
    }


@router.get("")
def list_items(
    item_type: Literal["all", "lost", "found"] = "all",
    status: Literal["open", "all", "returned", "revoked"] = "open",
    category: str | None = None,
    campus: str | None = None,
    query: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sort_by: Literal["created_at", "event_time", "relevance"] = "created_at",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=50),
) -> dict:
    mode = get_data_mode()
    payload: dict = {
        "data_mode": mode,
        "item_type": item_type,
        "status": status,
        "limit": 100,
    }
    if category and category != "全部":
        payload["category"] = category
    if campus and campus != "全部":
        payload["campus"] = campus
    if date_from:
        payload["date_from"] = date_from
    if date_to:
        payload["date_to"] = date_to
    if query and query.strip():
        payload["query"] = query.strip()

    raw = search_items(payload)
    entries = raw.get("results", [])

    if sort_by == "created_at" and not (query and query.strip()):
        entries = sorted(
            entries,
            key=lambda e: str((e.get("item") or {}).get("created_at") or ""),
            reverse=True,
        )
    elif sort_by == "event_time":
        entries = sorted(
            entries,
            key=lambda e: str((e.get("item") or {}).get("event_time") or ""),
            reverse=True,
        )

    total = len(entries)
    start = (page - 1) * page_size
    page_entries = entries[start : start + page_size]

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "results": [
            {
                "item": _decorate_item(entry.get("item", {})),
                "relevance": entry.get("relevance"),
            }
            for entry in page_entries
        ],
    }


@router.get("/{item_type}/{item_id}")
def get_item_detail(item_type: Literal["lost", "found"], item_id: str) -> dict:
    record = get_record(item_type, item_id, get_data_mode())
    return {"item": _decorate_item(record)}


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def _translate_cached(text: str, target_lang: Literal["en", "zh"]) -> tuple[str, bool]:
    clean = str(text or "").strip()
    if not clean:
        return "", True
    if target_lang == "en" and not _has_cjk(clean):
        return clean, True
    cached = get_cached_translation(clean, target_lang)
    if cached is not None:
        return cached, True
    translated = llm.translate_public_text(clean, target_lang=target_lang)
    if translated:
        save_cached_translation(clean, translated, target_lang)
    return translated or clean, False


@router.post("/{item_type}/{item_id}/translate")
def translate_item_public_fields(
    item_type: Literal["lost", "found"],
    item_id: str,
    target_lang: Literal["en", "zh"] = Query(default="en"),
) -> dict:
    """按需翻译公开物品描述与交接地点（结果写入本地 SQLite 缓存，绝不接触私密字段）。"""
    record = get_record(item_type, item_id, get_data_mode())
    pub = public_item(record)
    raw_desc = str(pub.get("description") or "").strip()
    raw_handover = str(pub.get("handover_location") or "").strip()

    desc_en, desc_cached = _translate_cached(raw_desc, target_lang)
    handover_en, handover_cached = _translate_cached(raw_handover, target_lang)
    return {
        "item_id": pub.get("id", item_id),
        "target_lang": target_lang,
        "description": desc_en,
        "handover_location": handover_en,
        "cached": bool(desc_cached and handover_cached),
    }


def _build_register_payload(body: RegisterItemRequest) -> dict:
    payload: dict = {
        "data_mode": get_data_mode(),
        "confirm": True,
        "text": body.text,
        "contact_alias": body.contact_alias,
        "image_path": body.image_path,
        "duplicate_acknowledged": body.duplicate_acknowledged,
    }
    for field in ("category", "subcategory", "color", "brand", "campus", "zone", "place", "floor", "event_time", "description"):
        val = getattr(body, field)
        if val is not None and str(val).strip():
            payload[field] = str(val).strip()
    if body.verification_features:
        payload["verification_features"] = [f.model_dump() for f in body.verification_features]
    return payload


@router.post("/lost")
def api_register_lost(body: RegisterItemRequest) -> dict:
    if not body.text.strip() and not body.description:
        raise BusinessError("missing_description", "请填写物品描述。")
    result = register_lost(_build_register_payload(body))
    if result.get("item"):
        result["item"] = _decorate_item(result["item"])
    return result


@router.post("/found")
def api_register_found(body: RegisterItemRequest) -> dict:
    if not body.text.strip() and not body.description and not body.image_path:
        raise BusinessError("missing_description", "请填写物品文字描述。")
    public_text = body.text or body.description or ""
    for feat in body.verification_features:
        problems = _verification_input_problems(feat.question, feat.answer, public_text)
        if problems:
            raise BusinessError("invalid_verification_feature", "；".join(problems))
    result = register_found(_build_register_payload(body))
    if result.get("item"):
        result["item"] = _decorate_item(result["item"])
    return result
