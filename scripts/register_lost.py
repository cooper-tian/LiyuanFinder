"""失物登记：自然语言/结构化输入，信息不足时返回追问。

写入前先做重复登记扫描：高度相似时返回 duplicate_suspected，必须由用户确认是重复发布
（duplicate_acknowledged: true）才继续登记；脚本从不自动合并或删除记录。
"""
from __future__ import annotations

try:
    from .common import (
        BusinessError, build_draft, clarification_result, feature_policy_warnings,
        missing_fields, normalize_features, require_confirmation, run_cli,
        save_registration, validate_draft, validate_image,
    )
    from .duplicate_check import scan as scan_duplicates
except ImportError:
    from common import (
        BusinessError, build_draft, clarification_result, feature_policy_warnings,
        missing_fields, normalize_features, require_confirmation, run_cli,
        save_registration, validate_draft, validate_image,
    )
    from duplicate_check import scan as scan_duplicates


def register_lost(payload: dict) -> dict:
    data_mode = payload.get("data_mode", "formal")
    draft = build_draft(payload)
    if missing_fields(draft):
        return clarification_result(draft, "lost")
    validate_draft(draft)
    features = normalize_features(payload.get("verification_features"), draft["description"])
    warnings = feature_policy_warnings(features, draft["description"])
    image_path = validate_image(payload.get("image_path"))

    duplicates = scan_duplicates("lost", draft, data_mode)
    if duplicates["level"] == "high" and payload.get("duplicate_acknowledged") is not True:
        return {
            "success": True,
            "status": "duplicate_suspected",
            "registered": False,
            "data_mode": data_mode,
            "draft": draft,
            "duplicate_check": {
                **duplicates,
                "candidate_ids": [entry["item_id"] for entry in duplicates["candidates"]],
            },
            "message": "发现高度相似的失物登记。请先向用户确认是否为重复发布；确认是同一件事时传 "
                       "duplicate_acknowledged: true 并只登记一条，或改用 duplicate_check.py 的 "
                       "resolve 动作合并/更新（必须再次确认）。系统不会自动合并或删除任何记录。",
        }

    require_confirmation(payload)
    try:
        result = save_registration(
            "lost", draft, features, image_path, data_mode,
            str(payload.get("contact_alias", "")),
        )
    except TypeError as exc:
        raise BusinessError("invalid_input", str(exc)) from exc
    return {
        "success": True,
        "status": "registered",
        "data_mode": data_mode,
        **result,
        "image_linked": bool((result.get("item") or {}).get("image_path")),
        "image_path": (result.get("item") or {}).get("image_path", ""),
        "duplicate_check": {
            "level": duplicates["level"],
            "top_score": duplicates["top_score"],
            "compared_count": duplicates["compared_count"],
            "candidate_ids": [entry["item_id"] for entry in duplicates["candidates"]],
            "acknowledged": payload.get("duplicate_acknowledged") is True,
            "auto_merged": False,
        },
        "verification_policy_warnings": warnings,
        "message": "失物已登记。可运行 auto_match.py 生成待人工核查的匹配通知。",
    }


if __name__ == "__main__":
    run_cli(register_lost)
