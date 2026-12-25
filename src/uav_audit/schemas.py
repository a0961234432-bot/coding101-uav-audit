"""Strict Pydantic V2 schemas for red-team audit cards, patches, and HITL decisions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProposedPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    param: str = Field(..., min_length=3, max_length=64)
    new_value: float
    unit: str = Field(..., min_length=1, max_length=16)
    rationale: str = Field(..., min_length=8, max_length=240)


class AuditCard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str = Field(..., min_length=2, max_length=40)
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    target_metric: str = Field(..., min_length=2, max_length=64)
    diagnosis: str = Field(..., min_length=15, max_length=320)
    proposed_patch: ProposedPatch
    tradeoff: str = Field(..., min_length=10, max_length=240)


class RedTeamAuditReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["live_gemini", "offline_replay"]
    model_id: str = Field(..., min_length=2, max_length=80)
    cards: list[AuditCard] = Field(..., min_length=2, max_length=4)


class AuditDecisionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp_utc: str = Field(..., min_length=10, max_length=64)
    card_id: str = Field(..., min_length=2, max_length=40)
    action: Literal["APPROVE", "REJECT"]
    engineer_reason: str = Field(..., min_length=5, max_length=400)
    applied_patch: ProposedPatch | None = None
    metrics_before: dict[str, Any]
    metrics_after: dict[str, Any] | None = None

    @field_validator("engineer_reason")
    @classmethod
    def _strip_and_validate_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("engineer_reason must contain at least 5 non-whitespace characters")
        return cleaned
