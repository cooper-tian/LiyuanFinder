"""智能追问与二次匹配：只在候选接近时追问最有区分度的公开特征。

设计要点：
1. 初次匹配直接复用 match_items.py 的加权评分，保证分数来源一致。
2. 触发条件：前两名分差 < gap_threshold、匹配信息不足、或存在多个高分候选。
3. 问题选择先用候选公开特征差异规则，再按信息熵/信息增益排序：
   以候选集合的均匀熵为基准，计算某个特征把候选分组后的剩余熵，
   增益越大越能减少候选不确定性；同增益时优先权重更高的维度。
4. 每轮只问一个问题；问过的维度/特征不会重复询问；回答“不确定”即结束。
5. 回答只更新会话内的临时描述并重新调用匹配，不写数据库；
   只有显式 confirm=true 的 apply 动作才会把补充信息写回记录。
6. 只读取 public_item 公开字段，不读取 private/verification.json，
   不输出隐藏验证问题或答案。
"""
from __future__ import annotations

import math
import os
import re
import uuid
from collections import OrderedDict
from pathlib import Path

try:
    from .common import (
        BASE_DIR, BusinessError, data_path, ensure_list, get_record, load_json,
        normalize_text, now_iso, public_item, require_confirmation, resolve_campus,
        resolve_place, run_cli, save_json, update_json,
    )
    from .match_items import match_items
except ImportError:
    from common import (
        BASE_DIR, BusinessError, data_path, ensure_list, get_record, load_json,
        normalize_text, now_iso, public_item, require_confirmation, resolve_campus,
        resolve_place, run_cli, save_json, update_json,
    )
    from match_items import match_items

MAX_ROUNDS = 3
GAP_THRESHOLD = 5.0
HIGH_MATCH_SCORE = 85.0
SESSION_ID_PATTERN = re.compile(r"[a-f0-9]{16}")
UNCERTAIN_ANSWERS = {
    "不确定", "不知道", "不清楚", "无法确认", "说不好", "记不清", "忘了",
    "unknown", "unsure", "not sure", "skip", "跳过",
}
YES_ANSWERS = {"是", "有", "是的", "对", "对的", "yes", "y", "true", "1"}
NO_ANSWERS = {"否", "没有", "无", "不是", "不对", "no", "n", "false", "0"}

VALUE_DIMENSIONS = (
    {
        "key": "color",
        "label": "颜色",
        "weight": 0.15,
        "question": "你的物品更接近下列哪一种颜色？",
    },
    {
        "key": "brand",
        "label": "品牌",
        "weight": 0.10,
        "question": "你的物品是下列哪一个品牌？",
    },
    {
        "key": "subcategory",
        "label": "具体类型",
        "weight": 0.10,
        "question": "你的物品更接近下列哪一种具体类型？",
    },
    {
        "key": "location.campus",
        "label": "校区",
        "weight": 0.10,
        "question": "物品是在哪个校区丢失或拾取的？",
    },
    {
        "key": "location.place",
        "label": "具体地点",
        "weight": 0.10,
        "question": "物品更可能位于下列哪一个具体地点？",
    },
)

# 仅用于“外观细节”是否问题的候选特征词；均为公开描述中的常见属性，
# 不包含任何隐藏验证问题或答案。
ATTRIBUTE_KEYWORDS = (
    "透明保护壳", "保护壳", "保护套", "充电盒", "杯盖", "吸管", "笔帽",
    "贴纸", "标签", "划痕", "磨损", "裂纹", "污渍", "刻字", "刻有",
    "贴膜", "支架", "挂绳", "挂饰", "挂件", "钥匙扣", "徽章", "铃铛",
    "毛绒", "拉链", "网袋", "口袋", "肩带", "背带", "条纹", "图案",
    "反光条", "贴有", "印有",
)

UNKNOWN_VALUES = {"", "未知", "不详", "未提供", "none", "null"}


# ---------------------------------------------------------------------------
# 会话存储：仅保存临时状态，位于 .cache/，不属于业务数据库
# ---------------------------------------------------------------------------


def _session_dir(data_mode: str) -> Path:
    if data_mode not in {"formal", "test"}:
        raise BusinessError("invalid_data_mode", "data_mode 只能是 formal 或 test")
    override = os.environ.get("LIYUAN_SMART_QUESTIONING_DIR")
    base = Path(override) if override else BASE_DIR / ".cache" / "smart_questioning"
    directory = base / data_mode
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _session_path(session_id: str, data_mode: str) -> Path:
    if not SESSION_ID_PATTERN.fullmatch(str(session_id or "")):
        raise BusinessError("invalid_session_id", "session_id 格式无效")
    return _session_dir(data_mode) / f"{session_id}.json"


def _load_session(payload: dict) -> tuple[dict, Path]:
    data_mode = str(payload.get("data_mode", "formal"))
    session_id = str(payload.get("session_id") or "")
    path = _session_path(session_id, data_mode)
    if not path.is_file():
        raise BusinessError("session_not_found", "追问会话不存在或已过期，请重新开始")
    session = load_json(path, {})
    if session.get("data_mode") != data_mode:
        raise BusinessError("session_data_mode_mismatch", "会话与当前数据模式不一致")
    return session, path


def _save_session(session: dict, path: Path) -> None:
    session["updated_at"] = now_iso()
    save_json(path, session)


# ---------------------------------------------------------------------------
# 候选分析与信息增益
# ---------------------------------------------------------------------------


def _dimension_value(record: dict, key: str) -> str:
    if key.startswith("location."):
        location = record.get("location") or {}
        return str(location.get(key.split(".", 1)[1]) or "").strip()
    return str(record.get(key) or "").strip()


def _is_known(value: str) -> bool:
    return normalize_text(value) not in UNKNOWN_VALUES


def _entropy(group_sizes: list[int], total: int) -> float:
    if total <= 0:
        return 0.0
    return -sum((size / total) * math.log2(size / total) for size in group_sizes if size > 0)


def _partition(candidates: list[dict], values: list[str]) -> "OrderedDict[str, dict]":
    groups: "OrderedDict[str, dict]" = OrderedDict()
    for candidate, value in zip(candidates, values):
        key = normalize_text(value) if _is_known(value) else "__unknown__"
        group = groups.setdefault(key, {"value": value, "candidate_ids": [], "count": 0})
        group["candidate_ids"].append(candidate["item"]["id"])
        group["count"] += 1
    return groups


def _gain(candidates: list[dict], values: list[str]) -> dict:
    total = len(candidates)
    if total < 2:
        return {"gain_bits": 0.0, "base_bits": 0.0, "remaining_bits": 0.0, "groups": _partition(candidates, values)}
    base = math.log2(total)
    groups = _partition(candidates, values)
    remaining = sum(
        (group["count"] / total) * math.log2(group["count"]) for group in groups.values()
    )
    return {
        "gain_bits": round(max(0.0, base - remaining), 4),
        "base_bits": round(base, 4),
        "remaining_bits": round(max(0.0, remaining), 4),
        "groups": groups,
    }


def _focus_candidates(candidates: list[dict], negative_tokens: list[str]) -> list[dict]:
    top = candidates[:3]

    def contradicted(candidate: dict) -> bool:
        description = normalize_text(candidate["item"].get("description"))
        return any(normalize_text(token) and normalize_text(token) in description for token in negative_tokens)

    filtered = [candidate for candidate in top if not contradicted(candidate)]
    return filtered if len(filtered) >= 2 else top


def _value_options(groups: "OrderedDict[str, dict]") -> list[dict]:
    options = []
    for key, group in groups.items():
        if key == "__unknown__":
            continue
        options.append({
            "value": group["value"],
            "candidate_ids": list(group["candidate_ids"]),
            "count": group["count"],
        })
    options.sort(key=lambda option: (-option["count"], normalize_text(option["value"])))
    return options


def _select_question(focus: list[dict], source: dict, session: dict) -> dict | None:
    if not focus:
        return None
    asked_dimensions = set(session.get("asked_dimensions") or [])
    asked_tokens = set(session.get("asked_tokens") or [])
    negative_tokens = list(session.get("negative_tokens") or [])
    total = len(focus)
    base_bits = math.log2(total) if total > 1 else 0.0
    round_no = len(session.get("rounds") or []) + 1
    best: dict | None = None

    for spec in VALUE_DIMENSIONS:
        key = spec["key"]
        if key in asked_dimensions:
            continue
        if _is_known(_dimension_value(source, key)):
            continue  # 用户已经提供，不再重复询问
        values = [_dimension_value(candidate["item"], key) for candidate in focus]
        groups = _partition(focus, values)
        known_groups = [group for name, group in groups.items() if name != "__unknown__"]
        if len(known_groups) < 2 and total > 1:
            continue  # 该特征无法区分候选
        if total == 1 and not known_groups:
            continue
        stats = _gain(focus, values)
        options = _value_options(groups)
        if not options:
            continue
        question = {
            "id": f"Q{round_no}-{key}",
            "round": round_no,
            "dimension": key,
            "label": spec["label"],
            "kind": "value",
            "text": spec["question"],
            "options": options,
            "candidate_ids": [candidate["item"]["id"] for candidate in focus],
            "information_gain_bits": stats["gain_bits"],
            "candidate_entropy_bits": round(base_bits, 4),
            "expected_remaining_bits": stats["remaining_bits"],
            "dimension_weight": spec["weight"],
            "purpose": "reduce_uncertainty" if total > 1 else "complete_missing_info",
        }
        if "__unknown__" in groups:
            question["unknown_candidate_ids"] = list(groups["__unknown__"]["candidate_ids"])
        question["why"] = _question_why(question, spec["label"], stats, total)
        if best is None or _question_rank(question) > _question_rank(best):
            best = question

    source_description = normalize_text(source.get("description"))
    for keyword in ATTRIBUTE_KEYWORDS:
        normalized = normalize_text(keyword)
        if not normalized or normalized in asked_tokens:
            continue
        if normalized in source_description:
            continue  # 用户描述里已经出现，视为已提供
        if any(normalized in normalize_text(token) or normalize_text(token) in normalized for token in negative_tokens):
            continue
        present = [
            candidate for candidate in focus
            if normalized in normalize_text(candidate["item"].get("description"))
        ]
        if not present or len(present) == total:
            continue  # 全部有或全部没有，无法区分
        values = ["是" if candidate in present else "否" for candidate in focus]
        stats = _gain(focus, values)
        options = [
            {
                "value": "是",
                "candidate_ids": [candidate["item"]["id"] for candidate in present],
                "count": len(present),
            },
            {
                "value": "否",
                "candidate_ids": [
                    candidate["item"]["id"] for candidate in focus if candidate not in present
                ],
                "count": total - len(present),
            },
        ]
        question = {
            "id": f"Q{round_no}-description-{keyword}",
            "round": round_no,
            "dimension": "description",
            "label": "外观细节",
            "kind": "boolean",
            "token": keyword,
            "text": f"你的物品是否有「{keyword}」这一特征？",
            "options": options,
            "candidate_ids": [candidate["item"]["id"] for candidate in focus],
            "information_gain_bits": stats["gain_bits"],
            "candidate_entropy_bits": round(base_bits, 4),
            "expected_remaining_bits": stats["remaining_bits"],
            "dimension_weight": 0.10,
            "purpose": "reduce_uncertainty",
        }
        question["why"] = _question_why(question, f"外观细节「{keyword}」", stats, total)
        if best is None or _question_rank(question) > _question_rank(best):
            best = question

    return best


def _question_rank(question: dict) -> tuple[float, float, int]:
    return (
        float(question.get("information_gain_bits") or 0.0),
        float(question.get("dimension_weight") or 0.0),
        len(question.get("options") or []),
    )


def _question_why(question: dict, label: str, stats: dict, total: int) -> str:
    groups = len([option for option in question.get("options") or []])
    if total <= 1:
        return f"当前只有一个候选，追问「{label}」用于补齐缺失信息。"
    return (
        f"「{label}」可把 {total} 个候选分成 {groups} 组，"
        f"预期减少 {stats['gain_bits']:.2f} bit 不确定性"
        f"（候选熵 {math.log2(total):.2f} bit，剩余 {stats['remaining_bits']:.2f} bit）。"
    )


def _candidate_summary(result: dict) -> list[dict]:
    summary = []
    for rank, entry in enumerate(result.get("candidates") or [], start=1):
        item = entry.get("item") or {}
        image = (entry.get("breakdown") or {}).get("image") or {}
        summary.append({
            "rank": rank,
            "candidate_id": item.get("id"),
            "score": entry.get("score"),
            "match_level": entry.get("match_level"),
            "match_level_label": entry.get("match_level_label"),
            "effective_weight_percent": entry.get("effective_weight_percent"),
            "information_sufficient": entry.get("information_sufficient"),
            "item": {
                "id": item.get("id"),
                "category": item.get("category"),
                "subcategory": item.get("subcategory"),
                "color": item.get("color"),
                "brand": item.get("brand"),
                "location": item.get("location"),
                "event_time": item.get("event_time"),
                "description": item.get("description"),
                "image_path": item.get("image_path"),
            },
            "image": {
                "available": bool(image.get("available")),
                "similarity": image.get("similarity"),
            },
        })
    return summary


def _gap(candidates: list[dict]) -> float | None:
    if len(candidates) < 2:
        return None
    return round(float(candidates[0]["score"]) - float(candidates[1]["score"]), 2)


def _trigger_state(result: dict, gap_threshold: float) -> dict:
    candidates = result.get("candidates") or []
    gap = _gap(candidates)
    reasons = []
    if not candidates:
        reasons.append({"code": "no_candidate", "message": "没有达到最低分数的候选物品。"})
    if gap is not None and gap < gap_threshold:
        reasons.append({
            "code": "close_scores",
            "message": f"第一名与第二名仅相差 {gap:.2f} 分，低于 {gap_threshold:.0f} 分阈值。",
        })
    insufficient = [
        entry for entry in candidates[:3]
        if entry.get("information_sufficient") is False
    ]
    if insufficient:
        reasons.append({
            "code": "insufficient_information",
            "message": (
                f"{len(insufficient)} 个候选的有效权重低于 60%，"
                "当前分数不足以支持高度匹配结论。"
            ),
        })
    high = [entry for entry in candidates if float(entry.get("score") or 0) >= HIGH_MATCH_SCORE]
    if len(high) >= 2:
        reasons.append({
            "code": "multiple_high_scores",
            "message": f"存在 {len(high)} 个 85 分以上的高相似候选。",
        })
    return {
        "should_question": any(reason["code"] != "no_candidate" for reason in reasons),
        "gap": gap,
        "gap_threshold": gap_threshold,
        "candidate_count": len(candidates),
        "high_score_count": len(high),
        "insufficient_count": len(insufficient),
        "reasons": reasons,
    }


def _ambiguity(result: dict, gap_threshold: float) -> tuple[bool, float | None]:
    candidates = result.get("candidates") or []
    gap = _gap(candidates)
    insufficient = any(
        entry.get("information_sufficient") is False for entry in candidates[:3]
    )
    high = [entry for entry in candidates if float(entry.get("score") or 0) >= HIGH_MATCH_SCORE]
    ambiguous = (gap is not None and gap < gap_threshold) or insufficient or len(high) >= 2
    return ambiguous, gap


# ---------------------------------------------------------------------------
# 回答解析与临时描述更新
# ---------------------------------------------------------------------------


def _is_uncertain(answer: str) -> bool:
    return normalize_text(answer) in {normalize_text(value) for value in UNCERTAIN_ANSWERS}


def _parse_answer(question: dict, answer: str) -> dict:
    text = str(answer or "").strip()
    if not text:
        raise BusinessError("answer_required", "请提供回答，或回答“不确定”结束追问")
    if _is_uncertain(text):
        return {"uncertain": True, "value": "", "matched_option": None}

    if question.get("kind") == "boolean":
        normalized = normalize_text(text)
        if normalized in {normalize_text(value) for value in YES_ANSWERS}:
            return {"uncertain": False, "value": "是", "matched_option": True}
        if normalized in {normalize_text(value) for value in NO_ANSWERS}:
            return {"uncertain": False, "value": "否", "matched_option": True}
        raise BusinessError(
            "answer_not_understood",
            "这是一个是否问题，请回答“是”“否”或“不确定”。",
        )

    normalized = normalize_text(text)
    for option in question.get("options") or []:
        option_text = normalize_text(option.get("value"))
        if normalized == option_text:
            return {
                "uncertain": False,
                "value": option.get("value"),
                "matched_option": True,
            }
    for option in question.get("options") or []:
        option_text = normalize_text(option.get("value"))
        if option_text and (option_text in normalized or normalized in option_text):
            return {
                "uncertain": False,
                "value": option.get("value"),
                "matched_option": True,
            }
    # 用户提供了选项之外的具体值：保留原话，标记为自由文本，不推断、不补造。
    return {"uncertain": False, "value": text, "matched_option": False}


def _append_description(description: str, token: str) -> str:
    text = str(description or "").strip().rstrip("。；;，, ")
    if not text:
        return f"补充确认：{token}"
    return f"{text}；补充确认：{token}"


def _apply_answer_to_item(source: dict, question: dict, parsed: dict) -> dict:
    updated = dict(source)
    updated["location"] = dict(source.get("location") or {})
    dimension = question["dimension"]
    value = parsed["value"]
    change = None

    if dimension == "description":
        if parsed["value"] == "是":
            keyword = question.get("token") or ""
            description = str(updated.get("description") or "")
            if keyword and normalize_text(keyword) not in normalize_text(description):
                updated["description"] = _append_description(description, keyword)
                change = {"field": "description", "before": description, "after": updated["description"]}
            else:
                change = {"field": "description", "before": description, "after": description}
            return {
                "item": updated,
                "change": change,
                "accepted": ("description", keyword) if keyword else None,
            }
        change = {
            "field": "description",
            "before": str(updated.get("description") or ""),
            "after": str(updated.get("description") or ""),
            "note": "否定特征不写入描述，仅用于排除含该特征的候选",
        }
        return {"item": updated, "change": change, "accepted": None}

    if dimension == "location.campus":
        before = updated["location"].get("campus", "")
        updated["location"]["campus"] = resolve_campus(value) or value
        change = {"field": "location.campus", "before": before, "after": updated["location"]["campus"]}
        return {"item": updated, "change": change, "accepted": ("location.campus", updated["location"]["campus"])}

    if dimension == "location.place":
        before = updated["location"].get("place", "")
        campus = updated["location"].get("campus", "")
        updated["location"]["place"] = resolve_place(value, campus) or value
        change = {"field": "location.place", "before": before, "after": updated["location"]["place"]}
        return {"item": updated, "change": change, "accepted": ("location.place", updated["location"]["place"])}

    before = str(updated.get(dimension) or "")
    updated[dimension] = value
    change = {"field": dimension, "before": before, "after": value}
    return {"item": updated, "change": change, "accepted": (dimension, value)}


# ---------------------------------------------------------------------------
# 匹配调用与对比
# ---------------------------------------------------------------------------


def _run_match(session: dict, source: dict) -> dict:
    return match_items({
        "data_mode": session["data_mode"],
        "item_type": session["item_type"],
        "item": source,
        "top_n": session.get("top_n", 5),
        "min_score": session.get("min_score", 45),
        "weight_mode": session.get("weight_mode", "fixed"),
    })


def _candidate_id(entry: dict) -> str:
    """兼容 match_items 原始候选与已汇总的候选摘要。"""
    if entry.get("candidate_id"):
        return str(entry["candidate_id"])
    return str((entry.get("item") or {}).get("id") or "")


def _ranking(candidates: list[dict]) -> list[dict]:
    return [
        {
            "rank": rank,
            "candidate_id": _candidate_id(entry),
            "score": entry["score"],
            "match_level_label": entry.get("match_level_label"),
        }
        for rank, entry in enumerate(candidates, start=1)
    ]


def _comparison(before: list[dict], after: list[dict]) -> dict:
    before_rank = {_candidate_id(entry): (rank, entry["score"]) for rank, entry in enumerate(before, start=1)}
    after_rank = {_candidate_id(entry): (rank, entry["score"]) for rank, entry in enumerate(after, start=1)}
    ids = list(dict.fromkeys([*before_rank.keys(), *after_rank.keys()]))
    changes = []
    for candidate_id in ids:
        old_rank, old_score = before_rank.get(candidate_id, (None, None))
        new_rank, new_score = after_rank.get(candidate_id, (None, None))
        changes.append({
            "candidate_id": candidate_id,
            "before_rank": old_rank,
            "after_rank": new_rank,
            "rank_delta": (old_rank - new_rank) if old_rank and new_rank else None,
            "score_before": old_score,
            "score_after": new_score,
            "score_delta": round(new_score - old_score, 2) if old_score is not None and new_score is not None else None,
        })
    changes.sort(key=lambda entry: (entry["after_rank"] or 99, entry["before_rank"] or 99))
    return {
        "before": _ranking(before),
        "after": _ranking(after),
        "gap_before": _gap(before),
        "gap_after": _gap(after),
        "changes": changes,
    }


def _pending_supplements(session: dict) -> list[dict]:
    pending = []
    for entry in session.get("accepted") or []:
        pending.append({
            "field": entry["field"],
            "value": entry["value"],
            "question": entry["question"],
            "answer": entry["answer"],
        })
    return pending


# ---------------------------------------------------------------------------
# 动作：start / answer / apply / abort / status
# ---------------------------------------------------------------------------


def _start(payload: dict) -> dict:
    data_mode = str(payload.get("data_mode", "formal"))
    item_type = str(payload.get("item_type", ""))
    if item_type not in {"lost", "found"}:
        raise BusinessError("invalid_item_type", "item_type 必须是 lost 或 found")
    if payload.get("item_id"):
        source = get_record(item_type, str(payload["item_id"]), data_mode)
    elif isinstance(payload.get("item"), dict):
        source = dict(payload["item"])
        source.setdefault("type", item_type)
    else:
        raise BusinessError("missing_item", "请提供 item_id 或 item 对象")

    gap_threshold = float(payload.get("gap_threshold", GAP_THRESHOLD))
    max_rounds = int(payload.get("max_rounds", MAX_ROUNDS))
    if not 0 < gap_threshold <= 50:
        raise BusinessError("invalid_gap_threshold", "gap_threshold 应在 0-50 之间")
    if not 1 <= max_rounds <= MAX_ROUNDS:
        raise BusinessError("invalid_max_rounds", "max_rounds 应在 1-3 之间")

    session_id = uuid.uuid4().hex[:16]
    session = {
        "session_id": session_id,
        "data_mode": data_mode,
        "item_type": item_type,
        "item_id": source.get("id", ""),
        "status": "active",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "original_item": public_item(source),
        "current_item": public_item(source),
        "top_n": int(payload.get("top_n", 5)),
        "min_score": float(payload.get("min_score", 45)),
        "weight_mode": str(payload.get("weight_mode", "fixed")),
        "gap_threshold": gap_threshold,
        "max_rounds": max_rounds,
        "asked_dimensions": [],
        "asked_tokens": [],
        "negative_tokens": [],
        "accepted": [],
        "rounds": [],
        "snapshots": [],
        "ended_reason": "",
    }
    if session["weight_mode"] not in {"fixed", "adaptive"}:
        raise BusinessError("invalid_weight_mode", "weight_mode 只能是 fixed 或 adaptive")

    result = _run_match(session, session["current_item"])
    trigger = _trigger_state(result, gap_threshold)
    snapshot = {
        "stage": "initial",
        "candidates": _candidate_summary(result),
        "gap": trigger["gap"],
        "excluded_count": result.get("excluded_count", 0),
    }
    session["snapshots"].append(snapshot)
    session["initial_match"] = snapshot

    if not trigger["should_question"]:
        session["status"] = "ended"
        session["ended_reason"] = "no_trigger" if trigger["candidate_count"] else "no_candidate"
        path = _session_path(session_id, data_mode)
        _save_session(session, path)
        return {
            "success": True,
            "status": "no_candidate" if not trigger["candidate_count"] else "no_question_needed",
            "session_id": session_id,
            "data_mode": data_mode,
            "trigger": trigger,
            "initial_match": snapshot,
            "message": (
                "没有达到最低匹配分数的候选，建议调整查询条件或补充登记信息。"
                if not trigger["candidate_count"]
                else "候选差异已足够明显，无需追问。匹配分数仅供人工核查。"
            ),
        }

    question = _select_question(
        _focus_candidates(result.get("candidates") or [], session["negative_tokens"]),
        session["current_item"],
        session,
    )
    if question is None:
        session["status"] = "ended"
        session["ended_reason"] = "no_discriminating_feature"
        path = _session_path(session_id, data_mode)
        _save_session(session, path)
        return {
            "success": True,
            "status": "no_question_available",
            "session_id": session_id,
            "trigger": trigger,
            "initial_match": snapshot,
            "message": "候选之间没有可用于区分的公开特征，建议补充物品描述或转人工核查。",
        }

    session["current_question"] = question
    path = _session_path(session_id, data_mode)
    _save_session(session, path)
    return {
        "success": True,
        "status": "question_ready",
        "session_id": session_id,
        "data_mode": data_mode,
        "trigger": trigger,
        "initial_match": snapshot,
        "question": question,
        "rounds_used": 0,
        "max_rounds": max_rounds,
        "pending_supplements": [],
        "privacy": "只使用公开字段生成问题；不读取、不输出隐藏验证答案。",
        "message": "请一次只回答当前问题；回答“不确定”可结束追问。",
    }


def _answer(payload: dict) -> dict:
    session, path = _load_session(payload)
    if session.get("status") != "active":
        raise BusinessError("session_not_active", "该会话已结束，请重新开始追问")
    question = session.get("current_question") or {}
    if not question:
        raise BusinessError("no_pending_question", "当前没有待回答的问题")
    answer = str(payload.get("answer") or "").strip()
    parsed = _parse_answer(question, answer)
    rounds = session.setdefault("rounds", [])
    round_no = len(rounds) + 1

    session.setdefault("asked_dimensions", []).append(question["dimension"])
    if question.get("token"):
        session.setdefault("asked_tokens", []).append(question["token"])

    before_candidates = (session.get("snapshots") or [{}])[-1].get("candidates") or []

    if parsed["uncertain"]:
        session["status"] = "ended"
        session["ended_reason"] = "user_uncertain"
        rounds.append({
            "round": round_no,
            "question": question,
            "answer": answer,
            "interpretation": {"uncertain": True, "value": "", "matched_option": None},
            "source_change": None,
            "comparison": None,
        })
        session["current_question"] = None
        _save_session(session, path)
        return {
            "success": True,
            "status": "ended",
            "session_id": session["session_id"],
            "round": rounds[-1],
            "ended_reason": "user_uncertain",
            "rounds_used": round_no,
            "pending_supplements": _pending_supplements(session),
            "message": "已按你的回答结束追问，未写入数据库；可转人工核查。",
        }

    applied = _apply_answer_to_item(session["current_item"], question, parsed)
    session["current_item"] = applied["item"]
    if applied["accepted"]:
        field, value = applied["accepted"]
        session.setdefault("accepted", []).append({
            "field": field,
            "value": value,
            "question": question["text"],
            "answer": answer,
            "round": round_no,
            "at": now_iso(),
        })
    if question["dimension"] == "description" and parsed["value"] == "否":
        session.setdefault("negative_tokens", []).append(question.get("token") or "")

    result = _run_match(session, session["current_item"])
    after_snapshot = {
        "stage": f"round_{round_no}",
        "candidates": _candidate_summary(result),
        "gap": _gap(result.get("candidates") or []),
        "excluded_count": result.get("excluded_count", 0),
    }
    session["snapshots"].append(after_snapshot)
    comparison = _comparison(before_candidates, after_snapshot["candidates"])
    round_entry = {
        "round": round_no,
        "question": question,
        "answer": answer,
        "interpretation": parsed,
        "source_change": applied["change"],
        "comparison": comparison,
    }
    rounds.append(round_entry)

    ambiguous, gap = _ambiguity(result, session["gap_threshold"])
    next_question = None
    ended_reason = ""
    if round_no >= session["max_rounds"]:
        ended_reason = "max_rounds_reached"
    elif not ambiguous:
        ended_reason = "sufficiently_distinguished"
    else:
        next_question = _select_question(
            _focus_candidates(result.get("candidates") or [], session["negative_tokens"]),
            session["current_item"],
            session,
        )
        if next_question is None:
            ended_reason = "no_discriminating_feature"

    if ended_reason:
        session["status"] = "ended"
        session["ended_reason"] = ended_reason
        session["current_question"] = None
    else:
        session["current_question"] = next_question
    _save_session(session, path)

    return {
        "success": True,
        "status": "question_ready" if next_question else "ended",
        "session_id": session["session_id"],
        "round": round_entry,
        "next_question": next_question,
        "ended_reason": ended_reason or None,
        "rounds_used": round_no,
        "max_rounds": session["max_rounds"],
        "gap_after": gap,
        "pending_supplements": _pending_supplements(session),
        "privacy": "补充信息仅保存在本次会话中，未经确认不会写入数据库。",
        "message": (
            "已用补充信息重新匹配，请查看排名变化。"
            if next_question else "追问结束；仍不构成物品归属认定，请转人工核查。"
        ),
    }


def _apply(payload: dict) -> dict:
    session, path = _load_session(payload)
    if session.get("status") == "applied":
        raise BusinessError("already_applied", "该会话的补充信息已写入，请勿重复提交")
    if session.get("status") == "aborted":
        raise BusinessError("session_aborted", "会话已取消，不能写入补充信息")
    require_confirmation(payload)
    accepted = session.get("accepted") or []
    if not accepted:
        raise BusinessError("no_supplements", "本次会话没有可写入的补充信息")

    overwrite = payload.get("overwrite") is True
    filename = "lost_items.json" if session["item_type"] == "lost" else "found_items.json"
    applied: list[dict] = []
    skipped: list[dict] = []

    def mutate(records):
        ensure_list(records, filename)
        for record in records:
            if record.get("id") != session.get("item_id"):
                continue
            for entry in accepted:
                field, value = entry["field"], entry["value"]
                if field == "description":
                    token = str(value).replace("；补充确认：", "").strip()
                    description = str(record.get("description") or "")
                    if not token:
                        skipped.append({"field": field, "reason": "empty_value"})
                    elif normalize_text(token) in normalize_text(description):
                        skipped.append({"field": field, "reason": "already_present", "value": token})
                    else:
                        record["description"] = _append_description(description, token)
                        applied.append({"field": field, "value": token})
                    continue
                if field.startswith("location."):
                    location = dict(record.get("location") or {})
                    key = field.split(".", 1)[1]
                    current = str(location.get(key) or "").strip()
                    if current and not overwrite:
                        skipped.append({
                            "field": field,
                            "reason": "existing_value_kept",
                            "current": current,
                            "provided": value,
                        })
                    elif current == value:
                        skipped.append({"field": field, "reason": "already_present", "value": value})
                    else:
                        location[key] = value
                        record["location"] = location
                        applied.append({"field": field, "value": value})
                    continue
                current = str(record.get(field) or "").strip()
                if current and not overwrite:
                    skipped.append({
                        "field": field,
                        "reason": "existing_value_kept",
                        "current": current,
                        "provided": value,
                    })
                elif current == value:
                    skipped.append({"field": field, "reason": "already_present", "value": value})
                else:
                    record[field] = value
                    applied.append({"field": field, "value": value})
            record["supplements"] = list(record.get("supplements") or []) + [
                {
                    "field": entry["field"],
                    "value": entry["value"],
                    "question": entry["question"],
                    "answer": entry["answer"],
                    "confirmed_at": now_iso(),
                    "source": "smart_questioning",
                }
                for entry in accepted
            ]
            record["updated_at"] = now_iso()
            return records, public_item(record)
        raise BusinessError("item_not_found", f"未找到物品：{session.get('item_id')}")

    updated_item = update_json(data_path(filename, session["data_mode"]), [], mutate)
    session["status"] = "applied"
    session["applied"] = {
        "at": now_iso(),
        "fields": applied,
        "skipped": skipped,
    }
    session["current_question"] = None
    _save_session(session, path)
    return {
        "success": True,
        "status": "applied",
        "session_id": session["session_id"],
        "data_mode": session["data_mode"],
        "item_id": session["item_id"],
        "applied_fields": applied,
        "skipped_fields": skipped,
        "item": updated_item,
        "message": (
            "补充信息已写入记录。若字段原本已有值，默认保留原值；"
            "确需覆盖时显式传 overwrite: true。"
        ),
    }


def _abort(payload: dict) -> dict:
    session, path = _load_session(payload)
    if session.get("status") == "applied":
        raise BusinessError("already_applied", "补充信息已写入，无法取消")
    session["status"] = "aborted"
    session["ended_reason"] = "user_aborted"
    session["current_question"] = None
    _save_session(session, path)
    return {
        "success": True,
        "status": "aborted",
        "session_id": session["session_id"],
        "message": "追问已取消，未向数据库写入任何补充信息。",
    }


def _status(payload: dict) -> dict:
    session, _ = _load_session(payload)
    return {
        "success": True,
        "status": session.get("status"),
        "session_id": session["session_id"],
        "data_mode": session["data_mode"],
        "item_type": session["item_type"],
        "item_id": session.get("item_id"),
        "rounds_used": len(session.get("rounds") or []),
        "max_rounds": session.get("max_rounds"),
        "ended_reason": session.get("ended_reason"),
        "asked_dimensions": session.get("asked_dimensions"),
        "pending_supplements": _pending_supplements(session),
        "last_match": (session.get("snapshots") or [{}])[-1].get("candidates"),
        "applied": session.get("applied"),
    }


def smart_questioning(payload: dict) -> dict:
    action = str(payload.get("action", "start"))
    if action == "start":
        return _start(payload)
    if action == "answer":
        return _answer(payload)
    if action == "apply":
        return _apply(payload)
    if action == "abort":
        return _abort(payload)
    if action == "status":
        return _status(payload)
    raise BusinessError("invalid_action", "action 只能是 start、answer、apply、abort 或 status")


if __name__ == "__main__":
    run_cli(smart_questioning)
