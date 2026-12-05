"""受限验证库：唯一允许读取隐藏验证特征的模块。

设计约束（任何改动都必须保持）：
1. 没有任何动作会输出答案明文；`questions` 只返回问题文本。
2. 比对在库内部完成，对外只返回聚合结果，不返回逐题正确性。
3. 只接受拾物编号与答案，不接受文件路径，无法被诱导读取其他文件。
4. 不提供列举、导出、搜索答案的接口。
"""
from __future__ import annotations

from datetime import timedelta
from difflib import SequenceMatcher
from typing import Any

try:
    from .common import (
        BusinessError, data_path, ensure_dict, ensure_list, load_json,
        normalize_item_id, normalize_text, now_iso, parse_datetime,
    )
    from .security_policy import claim_rules
except ImportError:
    from common import (
        BusinessError, data_path, ensure_dict, ensure_list, load_json,
        normalize_item_id, normalize_text, now_iso, parse_datetime,
    )
    from security_policy import claim_rules


def _entry(found_id: str, data_mode: str) -> dict[str, Any]:
    private = ensure_dict(load_json(data_path("private/verification.json", data_mode), {}), "verification.json")
    return private.get(found_id) or {}


def _features(found_id: str, data_mode: str) -> list[dict[str, str]]:
    entry = _entry(found_id, data_mode)
    features = ensure_list(entry.get("features") or [], "verification.features")
    if not features:
        raise BusinessError("verification_not_available", "该物品没有可用的私有验证特征，请转人工核验")
    return features


def _answer_similarity(expected: str, supplied: str) -> float:
    left, right = normalize_text(expected), normalize_text(supplied)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if (left in right or right in left) and min(len(left), len(right)) >= 2:
        return 0.9
    return SequenceMatcher(None, left, right).ratio()


def questions_for(found_id: Any, data_mode: str = "formal") -> dict[str, Any]:
    """只返回问题文本与题量；永不返回答案。"""
    found_id = normalize_item_id(found_id)
    features = _features(found_id, data_mode)
    return {
        "questions": [feature["question"] for feature in features],
        "question_count": len(features),
        "detail_visibility": "staff_only",
    }


def evaluate(found_id: Any, answers: list[str], data_mode: str = "formal") -> dict[str, Any]:
    """库内比对：返回聚合分数与逐题相似度（供内部记录，不对外展示）。"""
    found_id = normalize_item_id(found_id)
    features = _features(found_id, data_mode)
    if not isinstance(answers, list) or len(answers) != len(features):
        raise BusinessError("invalid_answers", "answers 必须是与问题数量相同的数组，或以问题为键的对象")
    if any(not str(answer).strip() for answer in answers):
        raise BusinessError("invalid_answers", "所有验证问题均需作答")
    threshold = float(claim_rules().get("match_threshold", 0.75))
    checks = []
    for index, (feature, answer) in enumerate(zip(features, answers), start=1):
        score = _answer_similarity(feature["answer"], str(answer))
        checks.append({
            "question_index": index,
            "similarity": round(score, 4),
            "matched": score >= threshold,
        })
    total = round(sum(check["similarity"] for check in checks) / len(checks) * 100, 2)
    matched_count = sum(1 for check in checks if check["matched"])
    if total >= 80:
        band = "strong"
    elif total >= 50:
        band = "partial"
    else:
        band = "weak"
    return {
        "score": total,
        "band": band,
        "matched_count": matched_count,
        "question_count": len(features),
        "checks": checks,
        "detail_visibility": "staff_only",
    }


def public_evaluation(found_id: Any, answers: list[str], data_mode: str = "formal") -> dict[str, Any]:
    """对外结果：只有聚合分数与等级，没有逐题信息，没有任何答案。"""
    detail = evaluate(found_id, answers, data_mode)
    return {
        "score": detail["score"],
        "band": detail["band"],
        "matched_count": detail["matched_count"],
        "question_count": detail["question_count"],
        "detail_visibility": "staff_only",
        "message": "逐题比对结果只提供给人工审核人员，不向认领人展示。",
    }


def attempt_stats(found_id: Any, data_mode: str = "formal") -> dict[str, Any]:
    """统计窗口期内该拾物的验证提交次数与去重后的称呼数量。"""
    found_id = normalize_item_id(found_id)
    rules = claim_rules()
    limit = int(rules.get("attempt_limit", 5))
    window = int(rules.get("attempt_window_hours", 24))
    moment = parse_datetime(now_iso())
    claims = ensure_list(load_json(data_path("claims.json", data_mode), []), "claims.json")
    used = 0
    aliases: set[str] = set()
    last_created = None
    for record in claims:
        if str(record.get("found_item_id", "")) != found_id:
            continue
        created = parse_datetime(record.get("created_at")) if record.get("created_at") else None
        if created and moment - created > timedelta(hours=window):
            continue
        used += 1
        alias = str(record.get("claimant_alias") or "").strip()
        if alias:
            aliases.add(alias)
        if created and (last_created is None or created > last_created):
            last_created = created
    return {
        "attempts_used": used,
        "remaining_attempts": max(0, limit - used),
        "attempt_limit": limit,
        "attempt_window_hours": window,
        "distinct_aliases": len(aliases),
        "last_attempt_at": last_created.isoformat(timespec="seconds") if last_created else "",
    }


def final_claim(found_id: Any, data_mode: str = "formal") -> dict[str, Any] | None:
    """若该拾物已存在审核通过或已交接的认领申请，返回该申请（用于二次拦截）。"""
    found_id = normalize_item_id(found_id)
    claims = ensure_list(load_json(data_path("claims.json", data_mode), []), "claims.json")
    for record in claims:
        if str(record.get("found_item_id", "")) != found_id:
            continue
        if str(record.get("status")) in {"approved", "handed_over"}:
            return record
    return None


if __name__ == "__main__":
    from common import run_cli

    def handler(payload: dict[str, Any]) -> dict[str, Any]:
        data_mode = payload.get("data_mode", "formal")
        action = str(payload.get("action") or "status")
        if action == "questions":
            result = questions_for(payload.get("found_item_id", ""), data_mode)
            return {"success": True, "action": action, "found_item_id": normalize_item_id(payload.get("found_item_id", "")), **result}
        if action == "match":
            answers = payload.get("answers")
            if not isinstance(answers, list):
                raise BusinessError("invalid_answers", "answers 必须是数组")
            result = public_evaluation(payload.get("found_item_id", ""), [str(a) for a in answers], data_mode)
            return {"success": True, "action": action, "found_item_id": normalize_item_id(payload.get("found_item_id", "")), **result}
        if action == "attempts":
            result = attempt_stats(payload.get("found_item_id", ""), data_mode)
            return {"success": True, "action": action, "found_item_id": normalize_item_id(payload.get("found_item_id", "")), **result}
        if action == "status":
            private = ensure_dict(load_json(data_path("private/verification.json", data_mode), {}), "verification.json")
            return {
                "success": True,
                "action": action,
                "stored_item_count": len(private),
                "feature_count": sum(len(entry.get("features") or []) for entry in private.values()),
                "answer_readable_from_cli": False,
                "note": "受限库不提供任何导出答案的动作。",
            }
        raise BusinessError("invalid_action", "action 只能是 status/questions/match/attempts")

    run_cli(handler)
