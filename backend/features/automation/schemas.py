"""Pydantic schemas for smart portfolio reconciliation and daily health checkups."""
from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, field_validator


class VisionModelConfig(BaseModel):
    """Per-request user-supplied vision/LLM configuration (never persisted or logged)."""
    provider: Literal["gemini", "openai_compatible"] = "gemini"
    api_key: str = Field(..., min_length=6, max_length=512)
    model: Optional[str] = Field(default=None, max_length=120)
    base_url: Optional[str] = Field(default=None, max_length=512)

    @field_validator("api_key", "model", "base_url", mode="before")
    @classmethod
    def strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value


class ReconcilePreviewRequest(BaseModel):
    instruction: str = Field(default="", max_length=32000)
    images: list[str] = Field(default_factory=list, max_length=3)
    reconcile_mode: Literal["patch", "full_snapshot"] = "patch"
    vision: Optional[VisionModelConfig] = None


class HoldingDiffItem(BaseModel):
    item_id: str
    action: Literal["create", "update", "delete", "noop"]
    holding_id: Optional[int] = None
    type: Literal["stock", "fund"]
    code: str
    name: Optional[str] = None
    holding_amount: Optional[float] = None
    yield_rate: Optional[float] = None
    shares: Optional[float] = None
    cost_price: Optional[float] = None
    buy_date: Optional[str] = None
    before: Optional[dict[str, Any]] = None
    changes: list[str] = Field(default_factory=list)
    reason: str = ""
    confidence: float = 1.0
    selected: bool = True


class ReconcilePreviewResponse(BaseModel):
    parser_used: str
    reconcile_mode: Literal["patch", "full_snapshot"]
    summary: dict[str, int]
    items: list[HoldingDiffItem]
    warnings: list[str] = Field(default_factory=list)
    unmatched: list[str] = Field(default_factory=list)


class ReconcileApplyOperation(BaseModel):
    action: Literal["create", "update", "delete"]
    holding_id: Optional[int] = None
    type: Literal["stock", "fund"]
    code: str = Field(..., min_length=1, max_length=20)
    name: Optional[str] = Field(default=None, max_length=100)
    holding_amount: Optional[float] = None
    yield_rate: Optional[float] = None
    shares: Optional[float] = None
    cost_price: Optional[float] = None
    buy_date: Optional[str] = None


class ReconcileApplyRequest(BaseModel):
    operations: list[ReconcileApplyOperation] = Field(..., min_length=1, max_length=200)


class ReconcileApplyResponse(BaseModel):
    created: int
    updated: int
    deleted: int
    total_holdings: int


class CheckupItem(BaseModel):
    key: str
    title: str
    status: Literal["pass", "warn", "fail"]
    detail: str
    latency_ms: Optional[int] = None


class CheckupSuggestion(BaseModel):
    severity: Literal["high", "medium", "low"]
    category: Literal["bug", "data", "optimization", "risk"]
    title: str
    detail: str
    action_hint: str


class DailyCheckupResponse(BaseModel):
    checked_at: str
    overall_status: Literal["healthy", "warning", "error"]
    score: int
    summary: dict[str, Any]
    checks: list[CheckupItem]
    suggestions: list[CheckupSuggestion]
