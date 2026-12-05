"""Risk event handlers.

payment.created                      -> gather features, score, record, publish risk.assessed
payment.completed / payment.declined -> record the outcome (labels for later model training)

Shadow mode: nothing here can hold or block a payment. The ledger decides on
money independently; risk only observes and explains.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from services.risk_service.app import rules
from services.risk_service.app.models import (
    PaymentOutcome,
    RiskAssessment,
    outbox,
    processed_events,
)
from shared.events import streams
from shared.events.contracts import (
    PAYMENT_COMPLETED,
    PAYMENT_CREATED,
    PAYMENT_DECLINED,
    RISK_ASSESSED,
    PaymentCompleted,
    PaymentCreated,
    PaymentDeclined,
    PaymentKind,
    RiskAssessed,
    build_event,
    parse_payload,
)
from shared.events.envelope import EventEnvelope
from shared.events.outbox import add_to_outbox, mark_processed
from shared.utilities.app_factory import ServiceRuntime

logger = logging.getLogger(__name__)

SHADOW_MODE = True


def actor_of(payment: PaymentCreated):
    """The account whose behaviour is scored."""
    if payment.kind is PaymentKind.TRANSFER and payment.source_account_id is not None:
        return payment.source_account_id
    return payment.destination_account_id


async def gather_features(
    session: AsyncSession, payment: PaymentCreated, occurred_at: datetime
) -> rules.Features:
    actor = actor_of(payment)
    earlier = and_(
        RiskAssessment.actor_account_id == actor,
        RiskAssessment.payment_id != payment.payment_id,
        RiskAssessment.payment_created_at <= occurred_at,
    )
    same_kind = and_(
        earlier,
        RiskAssessment.kind == payment.kind.value,
        RiskAssessment.currency == payment.currency,
    )
    prior_count, prior_median = (
        await session.execute(
            select(
                func.count(),
                func.percentile_cont(0.5).within_group(RiskAssessment.amount),
            ).where(same_kind)
        )
    ).one()
    recent = await session.scalar(
        select(func.count()).where(
            earlier,
            RiskAssessment.payment_created_at
            > occurred_at - timedelta(seconds=rules.VELOCITY_WINDOW_SECONDS),
        )
    )
    counterparty_seen: bool | None = None
    if payment.kind is PaymentKind.TRANSFER:
        counterparty_seen = bool(
            await session.scalar(
                select(
                    exists().where(
                        earlier,
                        RiskAssessment.kind == PaymentKind.TRANSFER.value,
                        RiskAssessment.counterparty_account_id == payment.destination_account_id,
                    )
                )
            )
        )
    return rules.Features(
        kind=payment.kind,
        amount=payment.amount,
        currency=payment.currency,
        prior_count=prior_count,
        prior_median=round(prior_median) if prior_median is not None else None,
        velocity_60s=(recent or 0) + 1,
        counterparty_seen=counterparty_seen,
    )


async def handle_payment_event(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    if event.event_type == PAYMENT_CREATED:
        await _assess(event, runtime)
    elif event.event_type in (PAYMENT_COMPLETED, PAYMENT_DECLINED):
        await _record_outcome(event, runtime)


async def _assess(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    payment = parse_payload(event, PaymentCreated)
    async with runtime.require_db().session_factory() as session, session.begin():
        if not await mark_processed(session, processed_events, event):
            return  # redelivery: already scored
        features = await gather_features(session, payment, event.occurred_at)
        result = rules.assess(features)
        session.add(
            RiskAssessment(
                payment_id=payment.payment_id,
                event_id=event.event_id,
                kind=payment.kind.value,
                actor_account_id=actor_of(payment),
                counterparty_account_id=(
                    payment.destination_account_id if payment.kind is PaymentKind.TRANSFER else None
                ),
                amount=payment.amount,
                currency=payment.currency,
                score=result.score,
                level=result.level.value,
                rules=[
                    {"code": hit.code, "weight": hit.weight, "detail": hit.detail}
                    for hit in result.hits
                ],
                features=features.as_dict(),
                recommendation=result.recommendation,
                model_version=result.model_version,
                payment_created_at=event.occurred_at,
            )
        )
        await add_to_outbox(
            session,
            outbox,
            streams.RISK,
            build_event(
                RISK_ASSESSED,
                RiskAssessed(
                    payment_id=payment.payment_id,
                    score=result.score,
                    level=result.level,
                    rules=[hit.code for hit in result.hits],
                    recommendation=result.recommendation,
                    model_version=result.model_version,
                    shadow_mode=SHADOW_MODE,
                ),
                source=runtime.settings.service_name,
            ),
        )
    runtime.notify_outbox()
    log = logger.warning if result.level.value == "HIGH" else logger.info
    log(
        "risk assessed",
        extra={
            "payment_id": str(payment.payment_id),
            "score": result.score,
            "level": result.level.value,
            "rules": [hit.code for hit in result.hits],
        },
    )


async def _record_outcome(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    if event.event_type == PAYMENT_COMPLETED:
        outcome = parse_payload(event, PaymentCompleted)
        status, reason = "COMPLETED", None
    else:
        declined = parse_payload(event, PaymentDeclined)
        outcome, status, reason = declined, "DECLINED", declined.reason.value
    async with runtime.require_db().session_factory() as session, session.begin():
        if not await mark_processed(session, processed_events, event):
            return
        # Independent of the assessment row, so the order the two events arrive in
        # does not matter.
        await session.execute(
            pg_insert(PaymentOutcome)
            .values(
                payment_id=outcome.payment_id,
                status=status,
                reason=reason,
                decided_at=event.occurred_at,
            )
            .on_conflict_do_nothing(index_elements=["payment_id"])
        )
