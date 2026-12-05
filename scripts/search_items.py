"""公开物品查询：自然语言、模糊文本与组合条件。"""
from __future__ import annotations

import re
from datetime import timedelta

try:
    from .common import (
        BusinessError, data_path, ensure_list, extract_item_info, load_json,
        load_category_knowledge, normalize_item_id, normalize_text, parse_datetime,
        public_item, resolve_place, run_cli, text_similarity,
    )
except ImportError:
    from common import (
        BusinessError, data_path, ensure_list, extract_item_info, load_json,
        load_category_knowledge, normalize_item_id, normalize_text, parse_datetime,
        public_item, resolve_place, run_cli, text_similarity,
    )


def _contains(left: str, right: str) -> bool:
    left_norm, right_norm = normalize_text(left), normalize_text(right)
    return bool(left_norm and right_norm and (left_norm in right_norm or right_norm in left_norm))


def _resolve_category_name(value: object) -> str:
    """类别过滤词按知识库同义词归一（兼容旧类目名如「数码产品」→「电子产品」）。"""
    aliases = load_category_knowledge()["category_aliases"]
    return aliases.get(normalize_text(value), str(value or "").strip())


_normalize_item_id = normalize_item_id
_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _query_item_id(query: str) -> str:
    match = re.search(r"(?<![A-Za-z0-9])([LF])[\s-]?(\d{1,6})(?!\d)", query, re.IGNORECASE)
    return _normalize_item_id(f"{match.group(1)}{match.group(2)}") if match else ""


def search_items(payload: dict) -> dict:
    data_mode = payload.get("data_mode", "formal")
    item_type = payload.get("item_type", "all")
    if item_type not in {"all", "lost", "found"}:
        raise BusinessError("invalid_item_type", "item_type 必须是 all、lost 或 found")
    query = str(payload.get("query", "")).strip()
    infer_filters = payload.get("infer_filters", True)
    inferred = extract_item_info(query) if query and infer_filters else {}
    filters = {
        "item_id": _normalize_item_id(payload.get("item_id") or payload.get("id") or _query_item_id(query)),
        "item_name": str(payload.get("item_name") or inferred.get("subcategory") or "").strip(),
        "category": payload.get("category") or inferred.get("category") or "",
        "color": payload.get("color") or inferred.get("color") or "",
        "brand": payload.get("brand") or inferred.get("brand") or "",
        "campus": payload.get("campus") or inferred.get("location", {}).get("campus", ""),
        "location": payload.get("location") or inferred.get("location", {}).get("place", ""),
        "status": payload.get("status") or "open",
    }
    date_from = parse_datetime(payload.get("date_from")) if payload.get("date_from") else None
    date_to = parse_datetime(payload.get("date_to")) if payload.get("date_to") else None
    if date_from and date_to and date_from > date_to:
        raise BusinessError("invalid_date_range", "date_from 不能晚于 date_to")
    limit = int(payload.get("limit", 20))
    if not 1 <= limit <= 100:
        raise BusinessError("invalid_limit", "limit 必须在 1-100 之间")
    inferred_used = any(
        filters[key] for key in ("item_name", "category", "color", "brand", "campus", "location")
    )
    structured_only = bool(payload.get("structured_only", False))
    use_text_query = bool(query) and not filters["item_id"] and not (inferred_used and infer_filters) and not structured_only
    types = ("lost", "found") if item_type == "all" else (item_type,)
    results = []
    for current_type in types:
        filename = "lost_items.json" if current_type == "lost" else "found_items.json"
        records = ensure_list(load_json(data_path(filename, data_mode), []), filename)
        for record in records:
            if filters["status"] != "all" and record.get("status") != filters["status"]:
                continue
            record_id = _normalize_item_id(record.get("id", ""))
            if filters["item_id"] and not record_id.startswith(filters["item_id"]):
                continue
            if filters["item_name"]:
                name_pool = " ".join([
                    record.get("subcategory", ""), record.get("category", ""),
                    record.get("description", ""),
                ])
                item_name_norm = normalize_text(filters["item_name"])
                subcategory_norm = normalize_text(record.get("subcategory", ""))
                if not (
                    item_name_norm in normalize_text(name_pool)
                    or (subcategory_norm and subcategory_norm in item_name_norm)
                ):
                    continue
            if filters["category"] and not _contains(
                _resolve_category_name(record.get("category", "")),
                _resolve_category_name(filters["category"]),
            ):
                continue
            if filters["color"] and not _contains(record.get("color", ""), filters["color"]):
                continue
            if filters["brand"] and not _contains(record.get("brand", ""), filters["brand"]):
                continue
            location = record.get("location", {})
            if filters["campus"] and not _contains(location.get("campus", ""), filters["campus"]):
                continue
            if filters["location"]:
                record_campus = str(location.get("campus", ""))
                record_place = str(location.get("place", ""))
                canonical_place = resolve_place(record_place, record_campus)
                target_place = resolve_place(filters["location"], record_campus)
                if not (
                    _contains(record_place, filters["location"])
                    or _contains(canonical_place, target_place)
                    or _contains(location.get("zone", ""), filters["location"])
                ):
                    continue
            event_time = parse_datetime(record.get("event_time")) if record.get("event_time") else None
            if event_time is not None and _DATE_ONLY.fullmatch(str(record["event_time"]).strip()):
                # 仅含日期：表示当天未知时刻，按整天区间与查询时间范围求交集
                event_end = event_time + timedelta(days=1) - timedelta(seconds=1)
            else:
                event_end = event_time
            if date_from and (event_end is None or event_end < date_from):
                continue
            if date_to and (event_time is None or event_time > date_to):
                continue
            public = public_item(record)
            searchable = " ".join([
                record.get("id", ""), record.get("description", ""), record.get("category", ""),
                record.get("subcategory", ""), record.get("color", ""),
                record.get("brand", ""), location.get("campus", ""), location.get("place", ""),
                location.get("zone", ""), location.get("floor", ""),
            ])
            relevance = text_similarity(query, searchable) if use_text_query else 1.0
            if use_text_query and normalize_text(query) in normalize_text(searchable):
                relevance = 1.0
            if use_text_query and not payload.get("fuzzy", True) and normalize_text(query) not in normalize_text(searchable):
                continue
            if use_text_query and payload.get("fuzzy", True) and relevance < 0.08:
                continue
            results.append({"item": public, "relevance": round(relevance, 4)})
    results.sort(key=lambda entry: (entry["relevance"], entry["item"].get("created_at", "")), reverse=True)
    return {
        "success": True,
        "status": "completed",
        "data_mode": data_mode,
        "applied_filters": {key: value for key, value in filters.items() if value},
        "query_mode": "text" if use_text_query else "structured",
        "result_count": len(results),
        "results": results[:limit],
        "privacy": "公开结果不含联系方式、验证问题答案或内部私有字段。",
    }


if __name__ == "__main__":
    run_cli(search_items)
