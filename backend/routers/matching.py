"""智能匹配与智能追问路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from match_items import match_items
from smart_questioning import smart_questioning

from ..config import get_data_mode
from ..deps import require_auth
from ..schemas import (
    MatchRunRequest,
    QuestioningAnswerRequest,
    QuestioningApplyRequest,
    QuestioningStartRequest,
)
from .items import _decorate_item

router = APIRouter(prefix="/matching", tags=["matching"], dependencies=[Depends(require_auth)])


def _decorate_match_result(result: dict) -> dict:
    if result.get("source_item"):
        result["source_item"] = _decorate_item(result["source_item"])
    for entry in result.get("candidates", []):
        if entry.get("item"):
            entry["item"] = _decorate_item(entry["item"])
    return result


@router.post("/run")
def run_matching(body: MatchRunRequest) -> dict:
    result = match_items(
        {
            "data_mode": get_data_mode(),
            "item_type": body.item_type,
            "item_id": body.item_id,
            "min_score": body.min_score,
            "top_n": body.top_n,
            "weight_mode": body.weight_mode,
            "algorithm": "weighted",
        }
    )
    return _decorate_match_result(result)


@router.post("/questioning/start")
def start_questioning(body: QuestioningStartRequest) -> dict:
    return smart_questioning(
        {
            "action": "start",
            "data_mode": get_data_mode(),
            "item_type": body.item_type,
            "item_id": body.item_id,
            "min_score": body.min_score,
            "top_n": body.top_n,
            "weight_mode": body.weight_mode,
        }
    )


@router.post("/questioning/answer")
def answer_questioning(body: QuestioningAnswerRequest) -> dict:
    return smart_questioning(
        {
            "action": "answer",
            "data_mode": get_data_mode(),
            "session_id": body.session_id,
            "answer": body.answer,
        }
    )


@router.post("/questioning/apply")
def apply_questioning(body: QuestioningApplyRequest) -> dict:
    return smart_questioning(
        {
            "action": "apply",
            "data_mode": get_data_mode(),
            "session_id": body.session_id,
            "confirm": True,
        }
    )
