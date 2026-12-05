"""FastAPI Pydantic 请求/响应契约定义。"""
from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=200)


class VerificationFeatureInput(BaseModel):
    question: str = Field(..., min_length=1, max_length=300)
    answer: str = Field(..., min_length=1, max_length=300)


class RegisterItemRequest(BaseModel):
    text: str = Field(default="", max_length=4000)
    category: str | None = None
    subcategory: str | None = None
    color: str | None = None
    brand: str | None = None
    campus: str | None = None
    zone: str | None = None
    place: str | None = None
    floor: str | None = None
    event_time: str | None = None
    description: str | None = None
    contact_alias: str = Field(default="", max_length=100)
    image_path: str = Field(default="", max_length=300)
    verification_features: list[VerificationFeatureInput] = Field(default_factory=list)
    duplicate_acknowledged: bool = False


class MatchRunRequest(BaseModel):
    item_type: Literal["lost", "found"]
    item_id: str = Field(..., min_length=1, max_length=32)
    min_score: float = Field(default=45.0, ge=0, le=100)
    top_n: int = Field(default=5, ge=1, le=20)
    weight_mode: Literal["fixed", "adaptive"] = "adaptive"


class QuestioningStartRequest(BaseModel):
    item_type: Literal["lost", "found"]
    item_id: str = Field(..., min_length=1, max_length=32)
    min_score: float = Field(default=45.0, ge=0, le=100)
    top_n: int = Field(default=5, ge=2, le=20)
    weight_mode: Literal["fixed", "adaptive"] = "adaptive"


class QuestioningAnswerRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=64)
    answer: str = Field(..., min_length=1, max_length=500)


class QuestioningApplyRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=64)


class ClaimSubmitRequest(BaseModel):
    found_item_id: str = Field(..., min_length=1, max_length=32)
    lost_item_id: str | None = None
    claimant_alias: str = Field(default="线下认领人", max_length=100)
    answers: list[str] = Field(default_factory=list)
    manual_review_requested: bool = False


class AgentMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)


class AgentActionExecuteRequest(BaseModel):
    contact_alias: str = Field(default="", max_length=100)
    claimant_alias: str = Field(default="", max_length=100)
    image_path: str = Field(default="", max_length=300)
    verification_features: list[VerificationFeatureInput] = Field(default_factory=list)
    answers: list[str] = Field(default_factory=list)
    duplicate_acknowledged: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)
