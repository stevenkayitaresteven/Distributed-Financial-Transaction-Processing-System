"""Risk Engine HTTP API (read-only: scores are produced from events)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Float, func, literal, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from services.risk_service.app import rules
from services.risk_service.app.consumer import SHADOW_MODE
from services.risk_service.app.models import PaymentOutcome, RiskAssessment
from services.risk_service.app.schemas import (
    AssessmentPage,
    AssessmentRead,
    LevelOutcome,
    ModelInfo,
    OutcomeRead,
    RiskSummary,
    RuleHitCount,
    RuleHitRead,
    RuleRead,
    ScoreBand,
)
from shared.events.contracts import RiskLevel
from shared.utilities.database import get_session

router = APIRouter(prefix="/v1/risk", tags=["risk"])


def _model_info() -> ModelInfo:
    return ModelInfo(
        version=rules.MODEL_VERSION,
        kind="rules",
        shadow_mode=SHADOW_MODE,
        high_threshold=rules.HIGH_THRESHOLD,
        medium_threshold=rules.MEDIUM_THRESHOLD,
    )


def _read(assessment: RiskAssessment, outcome: PaymentOutcome | None) -> AssessmentRead:
    return AssessmentRead(
        payment_id=assessment.payment_id,
        kind=assessment.kind,
        actor_account_id=assessment.actor_account_id,
        counterparty_account_id=assessment.counterparty_account_id,
        amount=assessment.amount,
        currency=assessment.currency,
        score=assessment.score,
        level=assessment.level,
        rules=[RuleHitRead(**hit) for hit in assessment.rules],
        features=assessment.features,
        recommendation=assessment.recommendation,
        model_version=assessment.model_version,
        shadow_mode=SHADOW_MODE,
        payment_created_at=assessment.payment_created_at,
        assessed_at=assessment.created_at,
        outcome=(
            OutcomeRead(status=outcome.status, reason=outcome.reason, decided_at=outcome.decided_at)
            if outcome is not None
            else None
        ),
    )


@router.get("/assessments", response_model=AssessmentPage)
async def list_assessments(
    level: RiskLevel | None = Query(default=None),
    min_score: float = Query(default=0.0, ge=0.0, le=1.0),
    account_id: UUID | None = Query(default=None, description="As sender or recipient"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> AssessmentPage:
    query = select(RiskAssessment, PaymentOutcome).outerjoin(
        PaymentOutcome, PaymentOutcome.payment_id == RiskAssessment.payment_id
    )
    if level is not None:
        query = query.where(RiskAssessment.level == level.value)
    if min_score > 0:
        query = query.where(RiskAssessment.score >= min_score)
    if account_id is not None:
        query = query.where(
            or_(
                RiskAssessment.actor_account_id == account_id,
                RiskAssessment.counterparty_account_id == account_id,
            )
        )
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = await session.execute(
        query.order_by(RiskAssessment.created_at.desc(), RiskAssessment.id)
        .limit(limit)
        .offset(offset)
    )
    return AssessmentPage(
        items=[_read(assessment, outcome) for assessment, outcome in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.get("/assessments/{payment_id}", response_model=AssessmentRead)
async def get_assessment(
    payment_id: UUID, session: AsyncSession = Depends(get_session)
) -> AssessmentRead:
    row = (
        await session.execute(
            select(RiskAssessment, PaymentOutcome)
            .outerjoin(PaymentOutcome, PaymentOutcome.payment_id == RiskAssessment.payment_id)
            .where(RiskAssessment.payment_id == payment_id)
        )
    ).first()
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"payment {payment_id} has not been assessed"
        )
    return _read(*row)


@router.get("/rules", response_model=list[RuleRead])
async def list_rules() -> list[RuleRead]:
    return [
        RuleRead(
            code=rule.code,
            weight=rule.weight,
            applies_to=list(rule.applies_to),
            description=rule.description,
        )
        for rule in rules.RULES
    ]


@router.get("/summary", response_model=RiskSummary)
async def risk_summary(
    window_hours: int = Query(default=24, ge=1, le=24 * 366),
    session: AsyncSession = Depends(get_session),
) -> RiskSummary:
    window_start = datetime.now(UTC) - timedelta(hours=window_hours)
    in_window = RiskAssessment.created_at >= window_start

    by_level = {level: 0 for level in RiskLevel}
    for level, count in await session.execute(
        select(RiskAssessment.level, func.count()).where(in_window).group_by(RiskAssessment.level)
    ):
        by_level[RiskLevel(level)] = count

    band = func.least(func.floor(RiskAssessment.score * 10), 9).cast(Float)
    histogram = dict.fromkeys(range(10), 0)
    for lower, count in await session.execute(
        select(band, func.count()).where(in_window).group_by(band)
    ):
        histogram[int(lower)] = count

    hits = await session.execute(
        text(
            "SELECT hit->>'code' AS code, count(*) AS hits "
            "FROM risk.assessments a, jsonb_array_elements(a.rules) AS hit "
            "WHERE a.created_at >= :start GROUP BY 1 ORDER BY 2 DESC"
        ),
        {"start": window_start},
    )

    outcome_status = func.coalesce(PaymentOutcome.status, literal("PENDING"))
    outcomes = await session.execute(
        select(RiskAssessment.level, outcome_status, func.count())
        .outerjoin(PaymentOutcome, PaymentOutcome.payment_id == RiskAssessment.payment_id)
        .where(in_window)
        .group_by(RiskAssessment.level, outcome_status)
    )

    return RiskSummary(
        window_start=window_start,
        assessed=sum(by_level.values()),
        by_level=by_level,
        score_histogram=[
            ScoreBand(lower=round(lower / 10, 1), assessments=count)
            for lower, count in histogram.items()
        ],
        rule_hits=[RuleHitCount(code=code, hits=count) for code, count in hits],
        outcomes=[
            LevelOutcome(level=level, status=outcome, assessments=count)
            for level, outcome, count in outcomes
        ],
        model=_model_info(),
    )
