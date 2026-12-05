"""荔园寻物通 Agent 的白名单工具、参数校验与确认动作。

模型只能调用本模块导出的只读/准备型工具。任何数据库写入都必须由网页层在
用户点击确认后调用 execute_pending_action；模型工具参数中不存在 confirm。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable

try:
    from .common import (
        BusinessError, build_draft, missing_fields, now_iso, validate_draft,
    )
    from .duplicate_check import scan as scan_duplicates
    from .match_items import match_items
    from .register_found import register_found
    from .register_lost import register_lost
    from .search_items import search_items
    from .smart_questioning import smart_questioning
    from .verify_claim import verify_claim
except ImportError:  # pragma: no cover - CLI/import fallback
    from common import BusinessError, build_draft, missing_fields, now_iso, validate_draft
    from duplicate_check import scan as scan_duplicates
    from match_items import match_items
    from register_found import register_found
    from register_lost import register_lost
    from search_items import search_items
    from smart_questioning import smart_questioning
    from verify_claim import verify_claim


PENDING_ACTION_TTL_MINUTES = 15


def _object_schema(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_STRING = {"type": "string"}


TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_items",
            "description": "按公开字段查询校园失物或拾物。只读，不返回联系方式和隐藏验证信息。",
            "parameters": _object_schema({
                "item_type": {"type": "string", "enum": ["all", "lost", "found"]},
                "status": {"type": "string", "enum": ["all", "open", "returned", "revoked"]},
                "category": _STRING,
                "campus": _STRING,
                "query": _STRING,
                "date_from": _STRING,
                "date_to": _STRING,
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            }),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "match_items",
            "description": "用已登记的失物或拾物编号查找候选。只读，匹配结果不构成归属认定。",
            "parameters": _object_schema({
                "item_type": {"type": "string", "enum": ["lost", "found"]},
                "item_id": _STRING,
                "top_n": {"type": "integer", "minimum": 1, "maximum": 10},
                "min_score": {"type": "number", "minimum": 0, "maximum": 100},
                "weight_mode": {"type": "string", "enum": ["fixed", "adaptive"]},
            }, ["item_type", "item_id"]),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_smart_questioning",
            "description": "候选过于接近时开始智能追问，并返回一个公开特征问题。只读。",
            "parameters": _object_schema({
                "item_type": {"type": "string", "enum": ["lost", "found"]},
                "item_id": _STRING,
                "top_n": {"type": "integer", "minimum": 2, "maximum": 10},
                "min_score": {"type": "number", "minimum": 0, "maximum": 100},
                "weight_mode": {"type": "string", "enum": ["fixed", "adaptive"]},
            }, ["item_type", "item_id"]),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "answer_smart_question",
            "description": "回答当前智能追问并重新匹配；补充信息不会自动写回登记记录。",
            "parameters": _object_schema({"session_id": _STRING, "answer": _STRING}, ["session_id", "answer"]),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_register_lost",
            "description": "整理失物登记草稿。只生成待确认操作，不写入数据库。信息不足时返回追问。",
            "parameters": _object_schema({
                "text": _STRING, "category": _STRING, "subcategory": _STRING,
                "color": _STRING, "brand": _STRING, "campus": _STRING,
                "zone": _STRING, "place": _STRING, "floor": _STRING,
                "event_time": _STRING, "description": _STRING,
            }),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_register_found",
            "description": "整理拾物登记草稿。只生成待确认操作，不写入数据库。信息不足时返回追问。",
            "parameters": _object_schema({
                "text": _STRING, "category": _STRING, "subcategory": _STRING,
                "color": _STRING, "brand": _STRING, "campus": _STRING,
                "zone": _STRING, "place": _STRING, "floor": _STRING,
                "event_time": _STRING, "description": _STRING,
            }),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_claim",
            "description": "为开放的拾物生成认领验证表单。只读取问题，不提交答案或创建认领记录。",
            "parameters": _object_schema({
                "found_item_id": _STRING,
                "lost_item_id": _STRING,
            }, ["found_item_id"]),
        },
    },
]


def _fail(message: str) -> None:
    raise BusinessError("invalid_agent_tool_arguments", message)


def _validate_value(name: str, value: Any, schema: dict) -> None:
    expected = schema.get("type")
    valid = (
        (expected == "string" and isinstance(value, str))
        or (expected == "integer" and isinstance(value, int) and not isinstance(value, bool))
        or (expected == "number" and isinstance(value, (int, float)) and not isinstance(value, bool))
        or (expected == "boolean" and isinstance(value, bool))
    )
    if not valid:
        _fail(f"参数 {name} 类型错误，应为 {expected}")
    if "enum" in schema and value not in schema["enum"]:
        _fail(f"参数 {name} 不在允许范围内")
    if isinstance(value, (int, float)):
        if "minimum" in schema and value < schema["minimum"]:
            _fail(f"参数 {name} 小于最小值")
        if "maximum" in schema and value > schema["maximum"]:
            _fail(f"参数 {name} 大于最大值")


def _schema_for(name: str) -> dict:
    for tool in TOOL_SCHEMAS:
        if tool["function"]["name"] == name:
            return tool["function"]["parameters"]
    raise BusinessError("unknown_agent_tool", f"未注册的 Agent 工具：{name}")


def validate_tool_arguments(name: str, arguments: Any) -> dict:
    if not isinstance(arguments, dict):
        _fail("工具参数必须是 JSON 对象")
    schema = _schema_for(name)
    properties = schema["properties"]
    unknown = sorted(set(arguments) - set(properties))
    if unknown:
        _fail("工具包含未允许参数：" + "、".join(unknown))
    missing = [key for key in schema.get("required", []) if key not in arguments]
    if missing:
        _fail("工具缺少必填参数：" + "、".join(missing))
    for key, value in arguments.items():
        _validate_value(key, value, properties[key])
    return dict(arguments)


def _public_registration_draft(draft: dict) -> dict:
    return {
        "category": draft.get("category", ""),
        "subcategory": draft.get("subcategory", ""),
        "color": draft.get("color", ""),
        "brand": draft.get("brand", ""),
        "location": dict(draft.get("location") or {}),
        "event_time": draft.get("event_time", ""),
        "description": draft.get("description", ""),
    }


def _new_pending_action(action_type: str, display_payload: dict, execution_payload: dict) -> dict:
    return {
        "action_id": uuid.uuid4().hex,
        "action_type": action_type,
        "display_payload": display_payload,
        "execution_payload": execution_payload,
        "created_at": now_iso(),
    }


def _prepare_registration(kind: str, arguments: dict, data_mode: str) -> dict:
    draft = build_draft(arguments)
    missing = missing_fields(draft)
    if missing:
        labels = {
            "category": "物品属于什么类别？",
            "campus": "事件发生在粤海校区还是丽湖校区？",
            "place": "具体在哪个地点？",
            "event_time": "大概什么时候发生？",
            "description": "请补充颜色、外观等公开描述。",
        }
        return {
            "success": True,
            "status": "needs_more_info",
            "missing_fields": missing,
            "questions": [labels[field] for field in missing],
            "draft": _public_registration_draft(draft),
        }
    validate_draft(draft)
    duplicate = scan_duplicates(kind, draft, data_mode)
    duplicate_warning = duplicate.get("level") == "high"
    display = {
        "item_type": kind,
        "draft": _public_registration_draft(draft),
        "duplicate_warning": duplicate_warning,
        "duplicate_candidates": [entry.get("item_id") for entry in duplicate.get("candidates", [])][:5],
        "notice": "点击确认后才会写入数据库；匹配结果仍需人工核查。",
    }
    execution = {
        "data_mode": data_mode,
        **_public_registration_draft(draft),
    }
    location = execution.pop("location")
    execution.update(location)
    if duplicate_warning:
        execution["duplicate_acknowledged"] = True
    action = _new_pending_action(f"register_{kind}", display, execution)
    return {
        "success": True,
        "status": "confirmation_required",
        "message": "登记草稿已准备，必须由用户在操作卡片中确认后才会写入。",
        "_pending_action": action,
    }


def _search(arguments: dict, data_mode: str) -> dict:
    payload = {"data_mode": data_mode, "item_type": "all", "status": "open", "limit": 10, **arguments}
    result = search_items(payload)
    results = list(result.get("results") or [])[:20]
    result = {**result, "results": results}
    # 空结果由助手用文字说明，不生成占据页面的空卡片。
    cards = [{"type": "search_results", "results": results}] if results else []
    return {**result, "_cards": cards}


def _match(arguments: dict, data_mode: str) -> dict:
    payload = {
        "data_mode": data_mode, "top_n": 5, "min_score": 45,
        "weight_mode": "adaptive", "algorithm": "weighted", **arguments,
    }
    result = match_items(payload)
    candidates = list(result.get("candidates") or [])[:10]
    result = {**result, "candidates": candidates}
    card = {
        "type": "match_results",
        "source_item": result.get("source_item"),
        "candidates": candidates,
        "excluded_count": result.get("excluded_count", 0),
    }
    return {**result, "_cards": [card]}


def _start_questioning(arguments: dict, data_mode: str) -> dict:
    result = smart_questioning({"action": "start", "data_mode": data_mode, **arguments})
    cards = []
    if result.get("question"):
        cards.append({
            "type": "smart_question",
            "session_id": result.get("session_id"),
            "question": result.get("question"),
            "rounds_used": result.get("rounds_used", 0),
            "max_rounds": result.get("max_rounds", 3),
        })
    return {**result, "_cards": cards}


def _answer_question(arguments: dict, data_mode: str) -> dict:
    result = smart_questioning({"action": "answer", "data_mode": data_mode, **arguments})
    question = result.get("next_question")
    cards = []
    if question:
        cards.append({
            "type": "smart_question",
            "session_id": result.get("session_id"),
            "question": question,
            "rounds_used": result.get("rounds_used", 0),
            "max_rounds": result.get("max_rounds", 3),
        })
    return {**result, "_cards": cards}


def _prepare_claim(arguments: dict, data_mode: str) -> dict:
    payload = {"data_mode": data_mode, **arguments}
    result = verify_claim(payload)
    manual_only = result.get("status") == "manual_verification_required"
    if manual_only:
        payload["manual_review_requested"] = True
    display = {
        "found_item_id": arguments["found_item_id"],
        "lost_item_id": arguments.get("lost_item_id", ""),
        "questions": list(result.get("questions") or []),
        "attempt_limit": result.get("attempt_limit"),
        "attempts_used": result.get("attempts_used"),
        "remaining_attempts": result.get("remaining_attempts"),
        "manual_review_only": manual_only,
        "handover_location": result.get("handover_location", ""),
        "notice": (
            "该物品没有线上验证问题，可直接提交人工核验申请；归属和交接地点由工作人员确认。"
            if manual_only else "答案不会发送给大模型，提交后仍须工作人员人工审核。"
        ),
    }
    action = _new_pending_action("submit_claim", display, payload)
    return {
        "success": True,
        "status": "confirmation_required",
        "message": "认领验证表单已准备，答案必须由用户在安全表单中填写。",
        "_pending_action": action,
    }


_HANDLERS: dict[str, Callable[[dict, str], dict]] = {
    "search_items": _search,
    "match_items": _match,
    "start_smart_questioning": _start_questioning,
    "answer_smart_question": _answer_question,
    "prepare_register_lost": lambda args, mode: _prepare_registration("lost", args, mode),
    "prepare_register_found": lambda args, mode: _prepare_registration("found", args, mode),
    "prepare_claim": _prepare_claim,
}


def dispatch_tool(name: str, arguments: Any, context: dict | None = None) -> dict:
    """校验并执行一个白名单 Agent 工具。"""
    clean = validate_tool_arguments(name, arguments)
    context = context or {}
    data_mode = str(context.get("data_mode", "formal"))
    if data_mode not in {"formal", "test"}:
        raise BusinessError("invalid_data_mode", "data_mode 只能是 formal 或 test")
    return _HANDLERS[name](clean, data_mode)


def tool_result_for_model(result: dict) -> dict:
    """移除仅供可信 UI 使用的内部字段后再发给模型。"""
    public = {key: value for key, value in result.items() if not key.startswith("_")}
    if result.get("_pending_action"):
        action = result["_pending_action"]
        public["pending_action"] = {
            "action_id": action["action_id"],
            "action_type": action["action_type"],
            "display_payload": action["display_payload"],
            "created_at": action["created_at"],
        }
    return public


def _parse_created_at(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise BusinessError("invalid_pending_action", "待确认操作时间无效") from exc


def execute_pending_action(pending_action: dict, secure_fields: dict | None = None,
                           completed_action_ids: set[str] | None = None) -> dict:
    """由可信 UI 在用户点击确认后执行一次待确认写操作。"""
    required = {"action_id", "action_type", "display_payload", "execution_payload", "created_at"}
    if not isinstance(pending_action, dict) or not required.issubset(pending_action):
        raise BusinessError("invalid_pending_action", "待确认操作结构不完整")
    action_id = str(pending_action["action_id"])
    if completed_action_ids is not None and action_id in completed_action_ids:
        raise BusinessError("pending_action_already_used", "该操作已执行，请勿重复确认")
    created = _parse_created_at(str(pending_action["created_at"]))
    current = _parse_created_at(now_iso())
    if current - created > timedelta(minutes=PENDING_ACTION_TTL_MINUTES):
        raise BusinessError("pending_action_expired", "待确认操作已过期，请重新发起")

    secure_fields = dict(secure_fields or {})
    action_type = str(pending_action["action_type"])
    payload = dict(pending_action["execution_payload"])
    payload["confirm"] = True
    if action_type in {"register_lost", "register_found"}:
        unknown = set(secure_fields) - {"contact_alias", "image_path", "verification_features"}
        if unknown:
            raise BusinessError("invalid_secure_fields", "登记确认包含未允许字段")
        if action_type == "register_lost" and secure_fields.get("verification_features"):
            raise BusinessError("invalid_secure_fields", "失物登记不接受拾物认领验证特征")
        payload.update(secure_fields)
        handler = register_lost if action_type == "register_lost" else register_found
        result = handler(payload)
    elif action_type == "submit_claim":
        unknown = set(secure_fields) - {"answers", "claimant_alias"}
        if unknown:
            raise BusinessError("invalid_secure_fields", "认领确认包含未允许字段")
        if "answers" not in secure_fields and payload.get("manual_review_requested") is not True:
            raise BusinessError("invalid_answers", "请填写全部认领验证答案")
        payload.update(secure_fields)
        result = verify_claim(payload)
    else:
        raise BusinessError("invalid_pending_action", f"不允许执行的操作类型：{action_type}")

    return {
        "success": True,
        "status": "executed",
        "action_id": action_id,
        "action_type": action_type,
        "result": result,
    }


def result_json(result: dict) -> str:
    return json.dumps(tool_result_for_model(result), ensure_ascii=False, separators=(",", ":"), default=str)

