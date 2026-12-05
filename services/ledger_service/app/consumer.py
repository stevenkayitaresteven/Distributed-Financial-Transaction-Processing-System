"""Ledger event handlers: payment.created -> authorize and post; account.opened -> open."""

from __future__ import annotations

import logging

from sqlalchemy import select

from services.ledger_service.app.book import Posted, apply_payment, open_account
from services.ledger_service.app.models import (
    LedgerAccountKind,
    LedgerTransaction,
    outbox,
    processed_events,
)
from shared.events import streams
from shared.events.contracts import (
    ACCOUNT_OPENED,
    LEDGER_TRANSACTION_POSTED,
    LEDGER_TRANSACTION_REJECTED,
    PAYMENT_CREATED,
    AccountOpened,
    LedgerTransactionPosted,
    LedgerTransactionRejected,
    PaymentCreated,
    build_event,
    parse_payload,
)
from shared.events.envelope import EventEnvelope
from shared.events.outbox import add_to_outbox, mark_processed
from shared.utilities.app_factory import ServiceRuntime

logger = logging.getLogger(__name__)


async def handle_payment_event(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    if event.event_type != PAYMENT_CREATED:
        return  # payment.completed / payment.declined are for other consumers
    payment = parse_payload(event, PaymentCreated)
    source = runtime.settings.service_name

    async with runtime.require_db().session_factory() as session, session.begin():
        # Inbox first: a redelivered event stops here, so it can never post twice.
        if not await mark_processed(session, processed_events, event):
            logger.info(
                "duplicate payment.created skipped", extra={"event_id": str(event.event_id)}
            )
            return
        decided = await session.scalar(
            select(LedgerTransaction.id).where(LedgerTransaction.payment_id == payment.payment_id)
        )
        if decided is not None:
            logger.warning(
                "payment already decided; event ignored",
                extra={"payment_id": str(payment.payment_id), "transaction_id": str(decided)},
            )
            return

        outcome = await apply_payment(session, payment)
        if isinstance(outcome, Posted):
            reply = build_event(
                LEDGER_TRANSACTION_POSTED,
                LedgerTransactionPosted(
                    payment_id=payment.payment_id,
                    transaction_id=outcome.transaction_id,
                    postings=outcome.postings,
                ),
                source=source,
            )
        else:
            reply = build_event(
                LEDGER_TRANSACTION_REJECTED,
                LedgerTransactionRejected(
                    payment_id=payment.payment_id,
                    transaction_id=outcome.transaction_id,
                    reason=outcome.reason,
                    detail=outcome.detail,
                ),
                source=source,
            )
        await add_to_outbox(session, outbox, streams.LEDGER, reply)
    # Committed: postings, decision, inbox row and reply event, atomically.
    runtime.notify_outbox()
    logger.info(
        "payment posted" if isinstance(outcome, Posted) else "payment rejected",
        extra={
            "payment_id": str(payment.payment_id),
            "transaction_id": str(outcome.transaction_id),
            "reason": None if isinstance(outcome, Posted) else outcome.reason.value,
        },
    )


async def handle_account_event(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    if event.event_type != ACCOUNT_OPENED:
        return
    opened = parse_payload(event, AccountOpened)
    async with runtime.require_db().session_factory() as session, session.begin():
        # Idempotent by construction (INSERT ... ON CONFLICT DO NOTHING): no inbox needed.
        await open_account(
            session, opened.account_id, currency=opened.currency, kind=LedgerAccountKind.CUSTOMER
        )
