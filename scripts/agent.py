"""轻量 Agent Runtime：模型规划、白名单工具执行、观察结果并继续。

本模块不直接执行写操作。写操作只会以 PendingAction 返回给可信 UI，随后由
agent_tools.execute_pending_action 在用户点击确认后执行。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable

try:
    from . import llm
    from .agent_tools import TOOL_SCHEMAS, dispatch_tool, result_json
    from .common import BusinessError, _extract_datetime, now_iso
except ImportError:  # pragma: no cover
    import llm
    from agent_tools import TOOL_SCHEMAS, dispatch_tool, result_json
    from common import BusinessError, _extract_datetime, now_iso


def _positive_env_int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        return default
    return value if 1 <= value <= maximum else default


AGENT_MAX_STEPS = _positive_env_int("AGENT_MAX_STEPS", 6, 12)
AGENT_MAX_HISTORY_MESSAGES = _positive_env_int("AGENT_MAX_HISTORY_MESSAGES", 20, 100)
AGENT_MAX_OUTPUT_TOKENS = _positive_env_int("AGENT_MAX_OUTPUT_TOKENS", 1200, 8000)
AGENT_MAX_TOOL_CALLS = 12

SYSTEM_PROMPT = """你是深圳大学校园失物招领系统“荔园寻物通”的办事型智能助手。
你的职责是理解用户目标，并通过提供的工具完成查询、准备登记、匹配、智能追问和准备认领。

必须遵守：
1. 工具结果是唯一业务事实。不得编造物品编号、候选、分数、申请状态或数据库写入结果。
2. 登记和认领工具只会准备操作卡片；必须明确请用户点击卡片确认，不能声称已经写入。
3. 匹配分数只用于候选排序，不代表物品归属。认领始终需要工作人员人工审核和线下交接。
4. 不索取手机号、身份证号、员工令牌；不要求用户在聊天消息中发送认领验证答案。
5. 信息不足时一次提出最必要的问题。用户只是咨询时不要擅自登记。
6. 不执行管理员审核、交接、合并记录、数据分析或算法实验。
7. 使用简洁中文回答。若工具报错，解释可操作的下一步，不得伪造成功。
8. 用户说“今天、昨天、前天、昨晚、今晚”等相对时间时，必须依据下方当前北京时间直接换算，
   不要要求用户重复提供具体日期；可把相对时间原文交给登记工具，由服务端确定性转换。
"""


@dataclass
class AgentTurn:
    status: str
    assistant_message: str
    messages: list[dict]
    cards: list[dict] = field(default_factory=list)
    pending_actions: list[dict] = field(default_factory=list)
    tool_trace: list[dict] = field(default_factory=list)
    error: dict | None = None


def _sanitize_text(text: str) -> str:
    text = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机号已脱敏]", str(text))
    text = re.sub(r"(?<!\d)\d{17}[\dXx](?!\d)", "[证件号已脱敏]", text)
    text = re.sub(r"(?<!\d)\d{7,}(?!\d)", "[号码已脱敏]", text)
    return text[:8000]


def _clean_history(messages: list[dict]) -> list[dict]:
    if not isinstance(messages, list):
        raise BusinessError("invalid_agent_messages", "messages 必须是数组")
    cleaned = []
    for message in messages:
        if not isinstance(message, dict):
            raise BusinessError("invalid_agent_messages", "每条消息必须是对象")
        role = message.get("role")
        if role not in {"user", "assistant", "tool"}:
            raise BusinessError("invalid_agent_messages", f"不允许的消息角色：{role}")
        current = dict(message)
        if isinstance(current.get("content"), str):
            current["content"] = _sanitize_text(current["content"])
        cleaned.append(current)
    cleaned = cleaned[-max(1, AGENT_MAX_HISTORY_MESSAGES):]
    while cleaned and cleaned[0].get("role") == "tool":
        cleaned.pop(0)
    if cleaned and cleaned[0].get("role") == "assistant" and cleaned[0].get("tool_calls"):
        cleaned.pop(0)
        while cleaned and cleaned[0].get("role") == "tool":
            cleaned.pop(0)
    return cleaned


def _event_message(context: dict) -> dict | None:
    event = context.get("event")
    if not isinstance(event, dict):
        return None
    safe_event = {
        "type": str(event.get("type", "system_event")),
        "action_type": str(event.get("action_type", "")),
        "result": event.get("result"),
    }
    return {
        "role": "system",
        "content": "可信网页层刚完成以下事件。把它当作真实工具结果并决定下一步：\n"
                   + json.dumps(safe_event, ensure_ascii=False, default=str)[:12000],
    }


def _relative_time_message(history: list[dict]) -> dict | None:
    """把最近一条用户消息里的相对时间确定性换算后提供给模型。"""
    latest_user = next(
        (str(message.get("content") or "") for message in reversed(history) if message.get("role") == "user"),
        "",
    )
    if not any(marker in latest_user for marker in ("今天", "昨天", "前天", "今晚", "昨晚", "今早", "前晚")):
        return None
    resolved = _extract_datetime(latest_user)
    if not resolved:
        return None
    return {
        "role": "system",
        "content": f"服务端已将用户最近提供的相对事件时间换算为 {resolved}。直接使用该时间，不要再追问具体日期。",
    }


def _call_model(messages: list[dict]) -> dict:
    return llm.chat_with_tools(messages, TOOL_SCHEMAS, max_tokens=AGENT_MAX_OUTPUT_TOKENS)


def _history_output(working: list[dict]) -> list[dict]:
    """移除基础提示词和一次性可信事件，避免其进入下一轮用户历史。"""
    return [message for message in working[1:] if message.get("role") != "system"]


def run_agent(messages: list[dict], context: dict | None = None,
              llm_call: Callable[[list[dict], list[dict]], dict] | None = None) -> AgentTurn:
    """运行一次 Agent 回合，直到最终回答、待确认动作或达到安全上限。

    llm_call 仅用于测试注入；生产路径使用 llm.chat_with_tools。
    """
    context = dict(context or {})
    history = _clean_history(messages)
    runtime_prompt = SYSTEM_PROMPT + f"\n当前北京时间：{now_iso()}。"
    working = [{"role": "system", "content": runtime_prompt}, *history]
    relative_time = _relative_time_message(history)
    if relative_time:
        working.append(relative_time)
    event = _event_message(context)
    if event:
        working.append(event)
    cards: list[dict] = []
    pending_actions: list[dict] = []
    trace: list[dict] = []
    signatures: set[str] = set()
    total_tool_calls = 0

    caller = llm_call or (lambda msgs, schemas: _call_model(msgs))
    for step in range(1, max(1, AGENT_MAX_STEPS) + 1):
        try:
            response = caller(working, TOOL_SCHEMAS)
        except BusinessError as exc:
            return AgentTurn(
                status="error", assistant_message=exc.message, messages=_history_output(working),
                cards=cards, pending_actions=pending_actions, tool_trace=trace,
                error={"code": exc.code, "message": exc.message},
            )
        except Exception as exc:  # noqa: BLE001
            message = f"智能助手调用失败：{type(exc).__name__}"
            return AgentTurn(
                status="error", assistant_message=message, messages=_history_output(working),
                cards=cards, pending_actions=pending_actions, tool_trace=trace,
                error={"code": "agent_model_failed", "message": message},
            )

        content = str(response.get("content") or "").strip()
        tool_calls = response.get("tool_calls") or []
        if not isinstance(tool_calls, list):
            tool_calls = []
        if total_tool_calls + len(tool_calls) > AGENT_MAX_TOOL_CALLS:
            message = "本轮工具调用数量超过安全上限，已停止执行。请缩小请求范围后重试。"
            return AgentTurn(
                status="error", assistant_message=message, messages=_history_output(working),
                cards=cards, pending_actions=pending_actions, tool_trace=trace,
                error={"code": "agent_tool_limit_reached", "message": message},
            )
        if not tool_calls:
            if not content:
                message = "模型未返回可用内容，请重试或使用原功能页面。"
                return AgentTurn(
                    status="error", assistant_message=message, messages=_history_output(working),
                    cards=cards, pending_actions=pending_actions, tool_trace=trace,
                    error={"code": "empty_agent_response", "message": message},
                )
            working.append({"role": "assistant", "content": content})
            return AgentTurn(
                status="needs_confirmation" if pending_actions else "completed",
                assistant_message=content,
                messages=_history_output(working), cards=cards,
                pending_actions=pending_actions, tool_trace=trace,
            )

        prepared_calls = []
        response_signatures: set[str] = set()
        for index, call in enumerate(tool_calls, start=1):
            function = call.get("function") or {}
            name = str(function.get("name") or "")
            raw_arguments = str(function.get("arguments") or "{}")
            call_id = str(call.get("id") or f"agent_call_{step}_{index}")
            invalid_result = None
            try:
                parsed = json.loads(raw_arguments)
                canonical = json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            except (json.JSONDecodeError, TypeError) as exc:
                parsed = None
                canonical = raw_arguments
                invalid_result = {
                    "success": False,
                    "error": {"code": "invalid_tool_json", "message": f"工具参数不是有效 JSON：{exc}"},
                }
            signature = f"{name}:{canonical}"
            if signature in signatures or signature in response_signatures:
                message = "模型重复调用了相同工具，已停止以避免循环。"
                return AgentTurn(
                    status="error", assistant_message=message, messages=_history_output(working),
                    cards=cards, pending_actions=pending_actions, tool_trace=trace,
                    error={"code": "repeated_tool_call", "message": message},
                )
            response_signatures.add(signature)
            prepared_calls.append({
                "id": call_id, "name": name, "raw_arguments": raw_arguments,
                "parsed": parsed, "invalid_result": invalid_result, "signature": signature,
            })

        # DeepSeek 可能忽略 parallel_tool_calls=False。这里保留原始调用组的消息结构，
        # 但在本地严格按返回顺序执行；所有工具仍然只是只读或准备型，不会直接写库。
        working.append({
            "role": "assistant",
            "content": content or None,
            "tool_calls": [{
                "id": entry["id"],
                "type": "function",
                "function": {"name": entry["name"], "arguments": entry["raw_arguments"]},
            } for entry in prepared_calls],
        })
        signatures.update(response_signatures)
        total_tool_calls += len(prepared_calls)

        for entry in prepared_calls:
            name = entry["name"]
            tool_result = entry["invalid_result"]
            if tool_result is None:
                try:
                    tool_result = dispatch_tool(name, entry["parsed"], context)
                except BusinessError as exc:
                    tool_result = {"success": False, "error": {"code": exc.code, "message": exc.message}}
                except Exception as exc:  # noqa: BLE001
                    tool_result = {
                        "success": False,
                        "error": {"code": "agent_tool_failed", "message": f"{type(exc).__name__}: {exc}"},
                    }

            cards.extend(tool_result.get("_cards") or [])
            pending = tool_result.get("_pending_action")
            if pending:
                pending_actions.append(pending)
            trace.append({
                "step": step,
                "tool": name,
                "success": bool(tool_result.get("success", False)),
                "status": tool_result.get("status"),
                "error_code": (tool_result.get("error") or {}).get("code"),
            })
            working.append({
                "role": "tool", "tool_call_id": entry["id"], "content": result_json(tool_result),
            })

    message = "已达到本轮最多工具步骤，操作已停止；没有未经确认的写入。请缩小请求范围后重试。"
    return AgentTurn(
        status="error", assistant_message=message, messages=_history_output(working),
        cards=cards, pending_actions=pending_actions, tool_trace=trace,
        error={"code": "agent_max_steps_reached", "message": message},
    )

