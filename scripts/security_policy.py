"""安全策略与审计：重复登记阈值、验证问题规范、安全事件记录。

阈值集中在 knowledge/security_rules.json，脚本只读取不硬编码，便于审计与调整。
"""
from __future__ import annotations

import re
from typing import Any

try:
    from .common import (
        BusinessError, DATA_LABEL, data_path, ensure_dict, ensure_list,
        load_json, next_id, normalize_text, now_iso, update_json,
    )
except ImportError:
    from common import (
        BusinessError, DATA_LABEL, data_path, ensure_dict, ensure_list,
        load_json, next_id, normalize_text, now_iso, update_json,
    )

_RULES_CACHE: dict[str, Any] = {}

_DEFAULT_RULES: dict[str, Any] = {
    "duplicate_detection": {
        "weights": {"category": 0.35, "color": 0.15, "location": 0.25, "time": 0.15, "description": 0.10},
        "high_threshold": 90.0,
        "possible_threshold": 75.0,
        "candidate_limit": 5,
        "scan_window_days": 30,
        "time_rules": {
            "same_moment_hours": 2.0, "same_day": 0.75, "within_day_hours": 24.0,
            "within_day_score": 0.5, "within_window_score": 0.25,
        },
        "auto_merge": False,
        "auto_delete": False,
    },
    "claim_verification": {
        "attempt_limit": 5,
        "attempt_window_hours": 24,
        "match_threshold": 0.75,
        "max_questions": 5,
        "question_policy": {
            "forbid_closed_question": True, "forbid_answer_in_question": True,
            "forbid_answer_in_public_text": True, "forbid_generic_answer": True,
            "weak_answer_length": 2,
            "closed_markers": ["是否", "是不是", "有没有", "对不对", "能不能", "会不会", "吗", "嘛"],
            "generic_answers": ["是", "否", "对", "错", "有", "没有", "无", "是的", "不是", "yes", "no", "不知道"],
        },
        "anomaly_rules": {"alias_threshold": 3, "rapid_retry_seconds": 30, "consecutive_weak_threshold": 3},
    },
    "claim_review": {
        "require_staff_token": True,
        "handover_requires_approved": True,
        "reject_self_asserted_admin": True,
        "final_statuses": ["approved", "rejected", "handed_over"],
    },
}

_PHONE_OR_ID = re.compile(r"(?<!\d)(?:1\d{10}|\d{17}[\dXx])(?!\d)")


def rules() -> dict[str, Any]:
    """读取安全策略；文件缺失或损坏时使用内置默认值，并保持阈值语义一致。"""
    cached = _RULES_CACHE.get("rules")
    if cached is None:
        try:
            from .common import BASE_DIR
        except ImportError:  # pragma: no cover - 脚本直跑场景
            from common import BASE_DIR
        try:
            raw = load_json(BASE_DIR / "knowledge" / "security_rules.json", None)
        except BusinessError:
            raw = None
        merged = _deep_merge(_DEFAULT_RULES, raw if isinstance(raw, dict) else {})
        _RULES_CACHE["rules"] = merged
        cached = merged
    return cached


def _deep_merge(base: dict, override: dict) -> dict:
    result = {key: (value.copy() if isinstance(value, dict) else value) for key, value in base.items()}
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def duplicate_rules() -> dict[str, Any]:
    return rules()["duplicate_detection"]


def claim_rules() -> dict[str, Any]:
    return rules()["claim_verification"]


def review_rules() -> dict[str, Any]:
    return rules()["claim_review"]


# ---------------------------------------------------------------------------
# 验证问题规范：开放式、不含答案、不泄露到公开文本
# ---------------------------------------------------------------------------

def validate_feature(question: Any, answer: Any, public_text: str = "") -> list[str]:
    """校验一组隐藏验证特征是否符合防冒领要求；不合规抛 BusinessError。

    返回告警列表（不阻断），例如答案过短易被猜中。
    """
    policy = claim_rules()["question_policy"]
    question_text = str(question or "").strip()
    answer_text = str(answer or "").strip()
    if not question_text or not answer_text:
        raise BusinessError("invalid_verification", "验证问题和答案不能为空，答案最长 200 字")
    if len(answer_text) > 200:
        raise BusinessError("invalid_verification", "验证问题和答案不能为空，答案最长 200 字")
    if _PHONE_OR_ID.search(question_text) or _PHONE_OR_ID.search(answer_text):
        raise BusinessError("sensitive_data_rejected", "验证问题或答案不能包含手机号、证件号等敏感标识")

    normalized_answer = normalize_text(answer_text)
    normalized_question = normalize_text(question_text)
    if policy.get("forbid_answer_in_question", True) and len(normalized_answer) >= 2:
        if normalized_answer in normalized_question:
            raise BusinessError(
                "verification_answer_leaked",
                "验证问题中直接出现了答案，属于无效验证；请改为不提示答案的开放式提问",
            )
    if policy.get("forbid_generic_answer", True):
        generic = {normalize_text(item) for item in policy.get("generic_answers", [])}
        if normalized_answer in generic:
            raise BusinessError(
                "verification_answer_too_generic",
                "答案只能是「是/否/有/没有」等通用词，无法区分认领人；请改用具体特征的开放式提问",
            )
    if policy.get("forbid_closed_question", True):
        markers = policy.get("closed_markers", [])
        if any(normalize_text(marker) in normalized_question for marker in markers):
            raise BusinessError(
                "verification_question_closed",
                "验证问题必须开放式提问，不能是「是不是/有没有/…吗」这类是非题",
            )
    if policy.get("forbid_answer_in_public_text", True) and public_text and len(normalized_answer) >= 2:
        if normalized_answer in normalize_text(public_text):
            raise BusinessError(
                "verification_answer_in_public_text",
                "答案已出现在公开描述或图片说明中，任何查询者都能看到；请更换未公开的隐藏特征",
            )
    warnings: list[str] = []
    weak_length = int(policy.get("weak_answer_length", 2))
    if len(normalized_answer) < weak_length:
        warnings.append("答案长度不足 2 个字符，容易被逐个猜中，建议补充更具体的隐藏特征")
    if len(question_text) < 4:
        warnings.append("问题过短，可能不足以限定唯一答案")
    return warnings


# ---------------------------------------------------------------------------
# 安全审计：只记录事件元数据，不记录答案或逐项判定
# ---------------------------------------------------------------------------

def audit_path(data_mode: str):
    return data_path("private/security_audit.json", data_mode)


def append_audit(data_mode: str, event_type: str, **fields: Any) -> dict[str, Any]:
    """追加一条安全事件；不写入答案、不写入逐项正确性。"""
    timestamp = now_iso()

    def mutate(current):
        container = ensure_dict(current, "security_audit.json")
        events = ensure_list(container.setdefault("events", []), "security_audit.json.events")
        event = {
            "id": next_id(events, "E"),
            "type": event_type,
            "created_at": timestamp,
            "data_label": DATA_LABEL if data_mode == "test" else "正式登记数据",
            **fields,
        }
        events.append(event)
        return container, event

    return update_json(audit_path(data_mode), {"events": []}, mutate)


def audit_events(data_mode: str, event_type: str = "") -> list[dict[str, Any]]:
    container = ensure_dict(load_json(audit_path(data_mode), {"events": []}), "security_audit.json")
    events = ensure_list(container.get("events", []), "security_audit.json.events")
    if not event_type:
        return list(events)
    return [event for event in events if event.get("type") == event_type]
