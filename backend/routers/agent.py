"""智能助手 Agent 路由（严格维护 HITL 写库与敏感字段安全边界）。"""
from __future__ import annotations

import uuid
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from agent import run_agent
from agent_tools import execute_pending_action
from common import BusinessError
from match_items import match_items

from ..config import get_data_mode
from ..deps import get_or_create_sid, require_auth
from ..schemas import AgentActionExecuteRequest, AgentMessageRequest
from ..services.session_store import (
    delete_pending_action,
    get_agent_session,
    get_pending_action,
    list_pending_actions,
    mark_pending_action_executed,
    record_session_claim,
    reset_agent_session,
    save_agent_session,
    save_pending_action,
)
from .items import _decorate_item, _verification_input_problems

router = APIRouter(prefix="/agent", tags=["agent"], dependencies=[Depends(require_auth)])


def _public_pending_action(action: dict) -> dict:
    return {
        "action_id": action.get("action_id"),
        "action_type": action.get("action_type"),
        "display_payload": action.get("display_payload") or {},
        "expires_at": action.get("expires_at"),
    }


def _decorate_card(card: dict) -> dict:
    stored = dict(card)
    if not stored.get("card_id"):
        stored["card_id"] = uuid.uuid4().hex[:12]
    if stored.get("type") == "search_results":
        stored["results"] = [
            {"item": _decorate_item(e.get("item", e)), "relevance": e.get("relevance")}
            for e in (stored.get("results") or [])[:10]
        ]
    elif stored.get("type") == "match_results":
        if stored.get("source_item"):
            stored["source_item"] = _decorate_item(stored["source_item"])
        stored["candidates"] = [
            {**e, "item": _decorate_item(e.get("item") or {})}
            for e in (stored.get("candidates") or [])[:10]
        ]
    return stored


def _sanitize_executed_event(executed: dict) -> dict:
    result = executed.get("result") or {}
    action_type = executed.get("action_type")
    if action_type in {"register_lost", "register_found"}:
        item = dict(result.get("item") or {})
        for secret_key in ("contact_alias", "verification_features", "checks"):
            item.pop(secret_key, None)
        return {"status": result.get("status"), "item": item, "message": result.get("message")}
    claim = result.get("claim") or {}
    return {
        "status": result.get("status"),
        "claim": {
            k: claim.get(k)
            for k in ("id", "found_item_id", "lost_item_id", "status", "review_required", "created_at")
            if claim.get(k) is not None
        },
        "review_required": result.get("review_required", True),
        "message": result.get("message"),
    }


def _session_response(sid: str, state: dict) -> dict:
    try:
        import llm as _llm

        available = bool(_llm.llm_configured())
    except Exception:  # noqa: BLE001
        available = False
    return {
        "available": available,
        "messages": state.get("ui_messages", []),
        "cards": state.get("cards", []),
        "pending_actions": [_public_pending_action(a) for a in list_pending_actions(sid)],
        "tool_trace": state.get("tool_trace", []),
    }


def _apply_turn(sid: str, state: dict, turn) -> None:
    state["model_messages"] = turn.messages
    has_visual = bool(turn.cards or turn.pending_actions)
    if turn.assistant_message and not has_visual:
        state["ui_messages"].append({"role": "assistant", "content": turn.assistant_message})
    state["cards"] = [_decorate_card(c) for c in (turn.cards or [])][-10:]
    for action in turn.pending_actions or []:
        save_pending_action(sid, action)
    state["tool_trace"] = (state.get("tool_trace") or []) + list(turn.tool_trace or [])
    state["tool_trace"] = state["tool_trace"][-30:]
    save_agent_session(sid, state)


@router.get("/session")
def get_session(request: Request, response: Response) -> dict:
    sid = get_or_create_sid(request, response)
    state = get_agent_session(sid)
    return _session_response(sid, state)


@router.post("/session/reset")
def reset_session(request: Request, response: Response) -> dict:
    sid = get_or_create_sid(request, response)
    state = reset_agent_session(sid)
    return _session_response(sid, state)


@router.post("/messages")
def send_message(body: AgentMessageRequest, request: Request, response: Response) -> dict:
    sid = get_or_create_sid(request, response)
    state = get_agent_session(sid)
    prompt = body.content.strip()
    if not prompt:
        raise BusinessError("empty_message", "请输入消息内容。")

    state["cards"] = []
    state["ui_messages"].append({"role": "user", "content": prompt})
    state["model_messages"].append({"role": "user", "content": prompt})

    turn = run_agent(state["model_messages"], {"data_mode": get_data_mode()})
    _apply_turn(sid, state, turn)
    return _session_response(sid, state)


@router.delete("/actions/{action_id}")
def cancel_action(action_id: str, request: Request, response: Response) -> dict:
    sid = get_or_create_sid(request, response)
    delete_pending_action(sid, action_id)
    state = get_agent_session(sid)
    return _session_response(sid, state)


@router.post("/actions/{action_id}/execute")
def execute_action(
    action_id: str,
    body: AgentActionExecuteRequest,
    request: Request,
    response: Response,
) -> dict:
    sid = get_or_create_sid(request, response)
    action, already_executed = get_pending_action(sid, action_id)
    if action is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "action_not_found", "message": "待确认操作不存在或不属于当前会话。"},
        )
    if already_executed:
        raise HTTPException(
            status_code=409,
            detail={"code": "action_already_executed", "message": "该操作已完成，请勿重复提交。"},
        )

    action_type = action.get("action_type")
    display = action.get("display_payload") or {}

    secure_fields: dict = {}
    if action_type in {"register_lost", "register_found"}:
        secure_fields["contact_alias"] = body.contact_alias
        secure_fields["image_path"] = body.image_path
        if body.duplicate_acknowledged:
            secure_fields["duplicate_acknowledged"] = True
        if action_type == "register_found" and body.verification_features:
            draft_desc = str((display.get("draft") or {}).get("description") or "")
            for feat in body.verification_features:
                problems = _verification_input_problems(feat.question, feat.answer, draft_desc)
                if problems:
                    raise BusinessError("invalid_verification_feature", "；".join(problems))
            secure_fields["verification_features"] = [f.model_dump() for f in body.verification_features]
    elif action_type == "submit_claim":
        manual_only = display.get("manual_review_only") is True
        questions = display.get("questions") or []
        if not manual_only and (not questions or any(not a.strip() for a in body.answers)):
            raise BusinessError("missing_answers", "请完整回答全部验证问题。")
        secure_fields["claimant_alias"] = body.claimant_alias or "线下认领人"
        if not manual_only:
            secure_fields["answers"] = body.answers

    state = get_agent_session(sid)
    executed = execute_pending_action(action, secure_fields, set(state.get("completed_actions", [])))
    mark_pending_action_executed(sid, action_id)
    state["completed_actions"].append(action_id)
    state["cards"] = []

    public_result = _sanitize_executed_event(executed)
    if action_type in {"register_lost", "register_found"}:
        item_id = (public_result.get("item") or {}).get("id", "")
        msg = f"操作已确认并完成登记，编号 {item_id}。" if item_id else "操作已确认并完成登记。"
        state["ui_messages"].append({"role": "assistant", "content": msg})
        state["model_messages"].append({"role": "assistant", "content": msg})
        if action_type == "register_lost" and item_id:
            try:
                match_res = match_items(
                    {
                        "data_mode": get_data_mode(),
                        "item_type": "lost",
                        "item_id": item_id,
                        "min_score": 45,
                        "top_n": 5,
                        "weight_mode": "adaptive",
                        "algorithm": "weighted",
                    }
                )
                candidates = list(match_res.get("candidates") or [])[:5]
                if candidates:
                    state["cards"] = [
                        _decorate_card(
                            {
                                "type": "match_results",
                                "source_item": match_res.get("source_item"),
                                "candidates": candidates,
                                "excluded_count": match_res.get("excluded_count", 0),
                            }
                        )
                    ]
                    state["ui_messages"].append(
                        {
                            "role": "assistant",
                            "content": "已发现可能相似的拾物记录，请查看下方候选信息。匹配分数仅用于辅助筛选，认领仍需验证和人工审核。",
                        }
                    )
                else:
                    state["ui_messages"].append(
                        {
                            "role": "assistant",
                            "content": "暂未发现与该失物相似的拾物记录。登记信息已保存，您可以稍后再次查询。",
                        }
                    )
            except Exception:  # noqa: BLE001
                state["ui_messages"].append(
                    {
                        "role": "assistant",
                        "content": "登记已经保存，但本次候选匹配暂时无法完成，您可以稍后在智能匹配页重试。",
                    }
                )
        save_agent_session(sid, state)
        return _session_response(sid, state)

    claim_id = (public_result.get("claim") or {}).get("id", "")
    if claim_id:
        record_session_claim(sid, claim_id)
    msg = (
        f"认领申请 {claim_id} 已提交，正在等待工作人员审核。"
        if claim_id
        else "认领申请已提交，正在等待工作人员审核。"
    )
    state["ui_messages"].append({"role": "assistant", "content": msg})
    save_agent_session(sid, state)

    # 仅将脱敏的公开认领结果回调给 Agent（绝不包含答案）
    try:
        turn = run_agent(
            state["model_messages"],
            {
                "data_mode": get_data_mode(),
                "event": {
                    "type": "confirmed_action_result",
                    "action_type": action_type,
                    "result": public_result,
                },
            },
        )
        _apply_turn(sid, state, turn)
    except Exception:  # noqa: BLE001
        pass

    return _session_response(sid, state)
