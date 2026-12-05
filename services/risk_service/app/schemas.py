"""Risk Engine API contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from shared.events.contracts import PaymentKind, RiskLevel


class RuleHitRead(BaseModel):
    code: str
    weight: float
    detail: str


class OutcomeRead(BaseModel):
    status: str  # COMPLETED | DECLINED
    reason: str | None
    decided_at: datetime


class AssessmentRead(BaseModel):
    payment_id: UUID
    kind: PaymentKind
    actor_account_id: UUID
    counterparty_account_id: UUID | None
    amount: int
    currency: str
    score: float
    level: RiskLevel
    rules: list[RuleHitRead]
    features: dict[str, Any]
    recommendation: str
    model_version: str
    shadow_mode: bool
    payment_created_at: datetime
    assessed_at: datetime
    outcome: OutcomeRead | None  # None while the ledger has not decided yet


class AssessmentPage(BaseModel):
    items: list[AssessmentRead]  # newest first
    total: int
    limit: int
    offset: int


class RuleRead(BaseModel):
    code: str
    weight: float
    applies_to: list[PaymentKind]
    description: str


class ModelInfo(BaseModel):
    version: str
    kind: str  # "rules" now; "pytorch" in Phase 3b
    shadow_mode: bool
    high_threshold: float
    medium_threshold: float


class ScoreBand(BaseModel):
    lower: float  # scores in [lower, lower + 0.1); the last band includes 1.0
    assessments: int


class RuleHitCount(BaseModel):
    code: str
    hits: int


class LevelOutcome(BaseModel):
    level: RiskLevel
    status: str  # COMPLETED | DECLINED | PENDING (not decided yet)
    assessments: int


class RiskSummary(BaseModel):
    window_start: datetime
    assessed: int
    by_level: dict[RiskLevel, int]
    score_histogram: list[ScoreBand]
    rule_hits: list[RuleHitCount]
    outcomes: list[LevelOutcome]
    model: ModelInfo
