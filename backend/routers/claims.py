"""认领中心路由：获取开放式验证问题、提交认领与查询当前会话申请。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from common import BusinessError, data_path, ensure_list, load_json
from verify_claim import verify_claim

from ..config import get_data_mode
from ..deps import get_or_create_sid, require_auth
from ..schemas import ClaimSubmitRequest
from ..services.session_store import list_session_claims, record_session_claim

router = APIRouter(prefix="/claims", tags=["claims"], dependencies=[Depends(require_auth)])


@router.get("/questions/{found_id}")
def get_claim_questions(found_id: str) -> dict:
    result = verify_claim({"data_mode": get_data_mode(), "found_item_id": found_id})
    return {
        "found_item_id": result.get("found_item_id", found_id),
        "status": result.get("status"),
        "questions": result.get("questions", []),
        "attempts_used": result.get("attempts_used", 0),
        "attempt_limit": result.get("attempt_limit", 5),
        "manual_review_only": result.get("status") == "manual_verification_required",
        "handover_location": result.get("handover_location", ""),
    }


@router.post("")
def submit_claim(body: ClaimSubmitRequest, request: Request, response: Response) -> dict:
    sid = get_or_create_sid(request, response)
    if not body.manual_review_requested and (not body.answers or any(not a.strip() for a in body.answers)):
        raise BusinessError("missing_answers", "请完整回答所有验证问题。")

    payload: dict = {
        "data_mode": get_data_mode(),
        "found_item_id": body.found_item_id,
        "claimant_alias": body.claimant_alias.strip() or "线下认领人",
        "confirm": True,
    }
    if body.lost_item_id:
        payload["lost_item_id"] = body.lost_item_id
    if body.manual_review_requested:
        payload["manual_review_requested"] = True
    else:
        payload["answers"] = body.answers

    result = verify_claim(payload)
    claim = result.get("claim") or {}
    claim_id = str(claim.get("id") or "")
    if claim_id:
        record_session_claim(sid, claim_id)

    # 对外响应绝不包含 checks 或验证答案
    safe_claim = {
        k: claim.get(k)
        for k in ("id", "found_item_id", "lost_item_id", "status", "review_required", "created_at")
        if claim.get(k) is not None
    }
    return {
        "status": result.get("status"),
        "claim": safe_claim,
        "review_required": result.get("review_required", True),
        "ownership_determination": result.get("ownership_determination", "not_determined"),
        "handover_location": result.get("handover_location", ""),
        "message": result.get("message", "认领申请已提交，等待工作人员审核。"),
    }


@router.get("/mine")
def my_claims(request: Request, response: Response) -> dict:
    sid = get_or_create_sid(request, response)
    my_ids = set(list_session_claims(sid))
    if not my_ids:
        return {"claims": []}
    all_claims = ensure_list(load_json(data_path("claims.json", get_data_mode()), []), "claims.json")
    mine = [
        {
            k: c.get(k)
            for k in ("id", "found_item_id", "lost_item_id", "status", "review_required", "created_at")
            if c.get(k) is not None
        }
        for c in all_claims
        if c.get("id") in my_ids
    ]
    return {"claims": mine}
