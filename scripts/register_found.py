"""拾物登记：支持文字或项目内图片配合文字描述。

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


def register_found(payload: dict) -> dict:
    data_mode = payload.get("data_mode", "formal")
    # 图片理解：仅提供图片、未提供文字描述时，尝试用 DeepSeek 视觉理解图片，
    # 生成文字描述作为登记依据；LLM 不可用则仍要求用户补文字描述。
    if payload.get("image_path") and not (payload.get("text") or payload.get("description") or payload.get("image_description")):
        import os
        llm_enabled = os.environ.get("LIYUAN_ENABLE_LLM", "").lower() in {"1", "true", "yes", "on"}
        if llm_enabled:
            try:
                from . import llm
            except ImportError:
                try:
                    import llm
                except ImportError:
                    llm = None
            if llm is not None and llm.llm_available():
                image_path = payload.get("image_path")
                validated = validate_image(image_path)
                description = llm.describe_image(validated)
                if description:
                    payload = dict(payload)
                    payload["text"] = description
    draft = build_draft(payload)
    if missing_fields(draft):
        result = clarification_result(draft, "found")
        if payload.get("image_path") and not (payload.get("text") or payload.get("description") or payload.get("image_description")):
            result["questions"].insert(0, "未能通过图片理解识别物品，请补充该图片中物品的文字描述。")
        return result
    validate_draft(draft)
    features = normalize_features(payload.get("verification_features"), draft["description"])
    warnings = feature_policy_warnings(features, draft["description"])
    image_path = validate_image(payload.get("image_path"))

    duplicates = scan_duplicates("found", draft, data_mode)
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
            "message": "发现高度相似的拾物登记。请先向用户确认是否为同一件物品的重复发布；确认后传 "
                       "duplicate_acknowledged: true 只登记一条，或改用 duplicate_check.py 的 resolve "
                       "动作合并/更新（必须再次确认）。系统不会自动合并或删除任何记录。",
        }

    require_confirmation(payload)
    try:
        result = save_registration(
            "found", draft, features, image_path, data_mode,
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
        "message": (
            "拾物已登记。隐藏验证特征不会出现在公开查询中。"
            if features else
            "拾物已登记。该记录未设置隐藏验证特征，后续认领将转人工审批并在线下交接。"
        ),
    }


if __name__ == "__main__":
    run_cli(register_found)
