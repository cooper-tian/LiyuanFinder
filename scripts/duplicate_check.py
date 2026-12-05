"""重复登记检测与确认后的合并/更新。

原则：
1. 检测只读，不写任何业务数据；相似度只是线索，不是结论。
2. 只有用户明确确认（confirm: true）并指定 source/target 才允许合并或更新。
3. 合并保留两条记录，源记录标记为 merged 并指向目标，绝不删除数据。
"""
from __future__ import annotations

from typing import Any

try:
    from .common import (
        BusinessError, data_path, ensure_list, load_json, normalize_item_id,
        normalize_text, now_iso, parse_datetime, require_confirmation, resolve_place,
        run_cli, text_similarity, update_json,
    )
    from .security_policy import append_audit, duplicate_rules
except ImportError:
    from common import (
        BusinessError, data_path, ensure_list, load_json, normalize_item_id,
        normalize_text, now_iso, parse_datetime, require_confirmation, resolve_place,
        run_cli, text_similarity, update_json,
    )
    from security_policy import append_audit, duplicate_rules

FILENAME = {"lost": "lost_items.json", "found": "found_items.json"}
INACTIVE_STATUSES = {"merged", "revoked"}
UPDATABLE_FIELDS = ("category", "subcategory", "color", "brand", "event_time", "description")


def _location_of(record: dict) -> dict:
    location = record.get("location")
    if isinstance(location, dict):
        return location
    return {"campus": "", "place": str(location or ""), "zone": "", "floor": ""}


def _category_score(left: dict, right: dict) -> float | None:
    left_sub, right_sub = normalize_text(left.get("subcategory")), normalize_text(right.get("subcategory"))
    left_cat, right_cat = normalize_text(left.get("category")), normalize_text(right.get("category"))
    if left_sub and right_sub and left_sub == right_sub:
        return 1.0
    if left_cat and right_cat and left_cat == right_cat:
        return 0.6 if (left_sub or right_sub) else 1.0
    return 0.0


def _color_score(left: dict, right: dict) -> float | None:
    left_color, right_color = normalize_text(left.get("color")), normalize_text(right.get("color"))
    if not left_color or not right_color:
        return None
    return 1.0 if left_color == right_color else 0.0


def _location_score(left: dict, right: dict) -> tuple[float | None, dict]:
    left_loc, right_loc = _location_of(left), _location_of(right)
    left_campus = normalize_text(left_loc.get("campus"))
    right_campus = normalize_text(right_loc.get("campus"))
    detail = {"campus_match": None, "place_match": None,
              "left": f"{left_loc.get('campus', '')}·{left_loc.get('place', '')}",
              "right": f"{right_loc.get('campus', '')}·{right_loc.get('place', '')}"}
    if not left_campus or not right_campus:
        return None, detail
    detail["campus_match"] = left_campus == right_campus
    if left_campus != right_campus:
        return 0.0, detail
    left_place = resolve_place(left_loc.get("place"), left_loc.get("campus"))
    right_place = resolve_place(right_loc.get("place"), right_loc.get("campus"))
    if not left_place or not right_place:
        return 0.45, detail
    detail["place_match"] = normalize_text(left_place) == normalize_text(right_place)
    return (1.0 if detail["place_match"] else 0.45), detail


def _time_score(left: dict, right: dict, rules: dict) -> float:
    left_raw, right_raw = left.get("event_time"), right.get("event_time")
    left_time, right_time = parse_datetime(left_raw), parse_datetime(right_raw)
    if not left_time or not right_time:
        return 0.0
    time_rules = rules.get("time_rules", {})
    gap_hours = abs((right_time - left_time).total_seconds()) / 3600
    same_day = left_time.date() == right_time.date()
    if same_day:
        if len(str(left_raw)) == 10 or len(str(right_raw)) == 10:
            return float(time_rules.get("same_day", 0.75))
        if gap_hours <= float(time_rules.get("same_moment_hours", 2.0)):
            return 1.0
        return float(time_rules.get("same_day", 0.75))
    if gap_hours <= float(time_rules.get("within_day_hours", 24.0)):
        return float(time_rules.get("within_day_score", 0.5))
    window_days = float(rules.get("scan_window_days", 30))
    if gap_hours <= window_days * 24:
        return float(time_rules.get("within_window_score", 0.25))
    return 0.0


def score_pair(draft: dict, record: dict, rules: dict) -> dict[str, Any]:
    """按类别/颜色/地点/时间/描述五维打分；缺项维度不进分母。"""
    weights = rules.get("weights", {})
    dimensions: dict[str, Any] = {}
    available = 0.0
    total = 0.0

    category = _category_score(draft, record)
    if category is not None:
        dimensions["category"] = round(category, 4)
        available += float(weights.get("category", 0.35))
        total += float(weights.get("category", 0.35)) * category

    color = _color_score(draft, record)
    if color is not None:
        dimensions["color"] = round(color, 4)
        available += float(weights.get("color", 0.15))
        total += float(weights.get("color", 0.15)) * color

    location, location_detail = _location_score(draft, record)
    if location is not None:
        dimensions["location"] = round(location, 4)
        dimensions["location_detail"] = location_detail
        available += float(weights.get("location", 0.25))
        total += float(weights.get("location", 0.25)) * location

    time_score = _time_score(draft, record, rules)
    dimensions["time"] = round(time_score, 4)
    available += float(weights.get("time", 0.15))
    total += float(weights.get("time", 0.15)) * time_score

    description = text_similarity(draft.get("description"), record.get("description"))
    dimensions["description"] = round(description, 4)
    available += float(weights.get("description", 0.10))
    total += float(weights.get("description", 0.10)) * description

    score = round(total / available * 100, 2) if available else 0.0
    return {"score": score, "dimensions": dimensions, "available_weight": round(available, 4)}


def _reasons(scored: dict, draft: dict, record: dict) -> list[str]:
    dims = scored["dimensions"]
    reasons = []
    if dims.get("category") == 1.0:
        reasons.append("类别与子类一致")
    elif dims.get("category", 0) >= 0.6:
        reasons.append("类别一致但子类不同")
    if dims.get("color") == 1.0:
        reasons.append("颜色一致")
    elif dims.get("color") == 0.0:
        reasons.append("颜色不同")
    if dims.get("location") == 1.0:
        reasons.append("校区与地点一致")
    elif dims.get("location", 0) > 0:
        reasons.append("同校区但地点不同")
    elif dims.get("location") == 0.0:
        reasons.append("校区不同")
    if dims.get("time", 0) >= 0.5:
        reasons.append("时间接近")
    elif dims.get("time") == 0.0:
        reasons.append("时间差距较大")
    if dims.get("description", 0) >= 0.8:
        reasons.append("描述高度相似")
    return reasons


def scan(kind: str, draft: dict, data_mode: str = "formal") -> dict[str, Any]:
    """只读扫描同类型记录，返回相似候选与建议动作。"""
    if kind not in FILENAME:
        raise BusinessError("invalid_item_type", "item_type 必须是 lost 或 found")
    rules = duplicate_rules()
    high = float(rules.get("high_threshold", 90.0))
    possible = float(rules.get("possible_threshold", 75.0))
    limit = int(rules.get("candidate_limit", 5))
    records = ensure_list(load_json(data_path(FILENAME[kind], data_mode), []), FILENAME[kind])
    scan_days = float(rules.get("scan_window_days", 30))
    draft_time = parse_datetime(draft.get("event_time"))

    candidates = []
    compared = 0
    for record in records:
        if str(record.get("status")) in INACTIVE_STATUSES:
            continue
        record_time = parse_datetime(record.get("event_time")) if record.get("event_time") else None
        if draft_time and record_time is not None:
            if abs((record_time - draft_time).total_seconds()) / 86400 > scan_days:
                continue
        compared += 1
        scored = score_pair(draft, record, rules)
        if scored["score"] < possible * 0.6:
            continue
        level = "high" if scored["score"] >= high else ("possible" if scored["score"] >= possible else "low")
        candidates.append({
            "item_id": record.get("id"),
            "score": scored["score"],
            "level": level,
            "dimensions": scored["dimensions"],
            "reasons": _reasons(scored, draft, record),
            "record": {
                "id": record.get("id"),
                "status": record.get("status"),
                "category": record.get("category"),
                "subcategory": record.get("subcategory"),
                "color": record.get("color"),
                "brand": record.get("brand"),
                "location": _location_of(record),
                "event_time": record.get("event_time"),
                "description": record.get("description"),
                "created_at": record.get("created_at"),
                "data_label": record.get("data_label"),
            },
        })

    candidates.sort(key=lambda entry: entry["score"], reverse=True)
    candidates = candidates[:limit]
    top = candidates[0]["score"] if candidates else 0.0
    level = "none"
    if top >= high:
        level = "high"
    elif top >= possible:
        level = "possible"
    return {
        "item_type": kind,
        "level": level,
        "top_score": top,
        "compared_count": compared,
        "candidate_count": len(candidates),
        "candidates": candidates,
        "thresholds": {"high": high, "possible": possible},
        "recommendation": "ask_user" if level in {"high", "possible"} else "proceed",
        "auto_merge": False,
        "auto_delete": False,
        "message": (
            "发现高度相似的已有登记，必须先询问用户是否为重复发布，不得直接合并或删除。"
            if level == "high" else
            "存在部分相似的已有登记，可提示用户核对是否为重复发布。"
            if level == "possible" else
            "未发现相似登记，可继续确认登记。"
        ),
    }


def _records_path(kind: str, data_mode: str):
    if kind not in FILENAME:
        raise BusinessError("invalid_item_type", "item_type 必须是 lost 或 found")
    return data_path(FILENAME[kind], data_mode)


def _find(records: list, item_id: str) -> dict:
    for record in records:
        if record.get("id") == item_id:
            return record
    raise BusinessError("item_not_found", f"未找到物品：{item_id}")


def resolve(payload: dict) -> dict[str, Any]:
    """按用户确认的决定处理重复：保留分开、合并或更新字段。"""
    kind = str(payload.get("item_type") or "").strip()
    data_mode = payload.get("data_mode", "formal")
    decision = str(payload.get("decision") or "").strip()
    if decision not in {"keep_separate", "merge", "update"}:
        raise BusinessError("invalid_decision", "decision 只能是 keep_separate、merge 或 update")
    require_confirmation(payload)
    source_id = normalize_item_id(payload.get("source_id", ""))
    target_id = normalize_item_id(payload.get("target_id", ""))
    reason = str(payload.get("reason") or "").strip()
    path = _records_path(kind, data_mode)
    timestamp = now_iso()

    def mutate(current):
        records = ensure_list(current, FILENAME[kind])
        if decision == "keep_separate":
            if not source_id:
                raise BusinessError("missing_source", "keep_separate 必须提供 source_id")
            _find(records, source_id)
            return records, {"decision": decision, "source_id": source_id, "target_id": target_id or None,
                             "changed": False, "records_total": len(records)}
        if decision == "merge":
            if not source_id or not target_id:
                raise BusinessError("missing_ids", "合并必须同时提供 source_id 与 target_id")
            if source_id == target_id:
                raise BusinessError("invalid_merge", "source_id 与 target_id 不能相同")
            source, target = _find(records, source_id), _find(records, target_id)
            if str(source.get("status")) == "merged":
                raise BusinessError("already_merged", f"{source_id} 已合并到 {source.get('merged_into')}")
            source["status"] = "merged"
            source["merged_into"] = target_id
            source["merged_at"] = timestamp
            source["merge_reason"] = reason or "用户确认重复发布"
            source["updated_at"] = timestamp
            merged_from = list(target.get("merged_from") or [])
            if source_id not in merged_from:
                merged_from.append(source_id)
            target["merged_from"] = merged_from
            target["updated_at"] = timestamp
            if payload.get("append_description") is True:
                source_description = str(source.get("description") or "").strip()
                if source_description and source_description not in str(target.get("description") or ""):
                    target["description"] = f"{target.get('description', '')}（合并自 {source_id}：{source_description}）"
            return records, {
                "decision": decision, "source_id": source_id, "target_id": target_id,
                "changed": True, "records_total": len(records),
                "source_status": source["status"],
                "target_merged_from": target["merged_from"],
            }
        # update
        if not target_id:
            raise BusinessError("missing_target", "更新必须提供 target_id")
        changes = payload.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise BusinessError("missing_changes", "更新必须提供非空 changes 对象")
        unknown = [key for key in changes if key not in (*UPDATABLE_FIELDS, "location")]
        if unknown:
            raise BusinessError("invalid_changes", f"不允许更新的字段：{', '.join(sorted(unknown))}")
        record = _find(records, target_id)
        applied = {}
        for key in UPDATABLE_FIELDS:
            if key in changes:
                record[key] = str(changes[key]).strip()
                applied[key] = record[key]
        if "location" in changes:
            location = changes["location"]
            if isinstance(location, str):
                record.setdefault("location", {})["place"] = location.strip()
            elif isinstance(location, dict):
                current_location = record.setdefault("location", {})
                for field in ("campus", "zone", "place", "floor"):
                    if location.get(field) is not None:
                        current_location[field] = str(location[field]).strip()
            else:
                raise BusinessError("invalid_location", "location 必须是字符串或包含 campus/place 的对象")
            applied["location"] = record["location"]
        record["updated_at"] = timestamp
        return records, {"decision": decision, "target_id": target_id, "changed": True,
                         "applied": applied, "records_total": len(records)}

    result = update_json(path, [], mutate)
    append_audit(data_mode, "duplicate_decision", item_type=kind, decision=decision,
                 source_id=source_id or None, target_id=target_id or None,
                 changed=result.get("changed"), reason=reason or "未提供",
                 operator="用户确认后由脚本执行")
    return {"success": True, "status": "resolved", "data_mode": data_mode, **result,
            "message": {
                "keep_separate": "已记录「不是重复」的决定，两条记录都保留，未修改任何业务字段。",
                "merge": "已按确认合并：源记录标记为 merged 并保留，可随时追溯，未删除任何数据。",
                "update": "已按确认更新目标记录的指定字段；未提供字段保持原值。",
            }[decision]}


def handler(payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "check").strip()
    data_mode = payload.get("data_mode", "formal")
    if action == "check":
        kind = str(payload.get("item_type") or "").strip()
        if payload.get("record_id"):
            record_id = normalize_item_id(payload.get("record_id", ""))
            records = ensure_list(load_json(_records_path(kind, data_mode), []), FILENAME.get(kind, "items.json"))
            draft = _find(records, record_id)
        else:
            draft = {
                "category": payload.get("category", ""),
                "subcategory": payload.get("subcategory", ""),
                "color": payload.get("color", ""),
                "brand": payload.get("brand", ""),
                "location": payload.get("location") or {
                    "campus": payload.get("campus", ""), "place": payload.get("place", ""),
                },
                "event_time": payload.get("event_time", ""),
                "description": payload.get("description", ""),
            }
        result = scan(kind, draft, data_mode)
        return {"success": True, "status": "checked", "data_mode": data_mode,
                "draft": {key: draft.get(key) for key in ("category", "subcategory", "color", "brand",
                                                          "location", "event_time", "description")},
                **result}
    if action == "resolve":
        return resolve(payload)
    raise BusinessError("invalid_action", "action 只能是 check 或 resolve")


if __name__ == "__main__":
    run_cli(handler)
