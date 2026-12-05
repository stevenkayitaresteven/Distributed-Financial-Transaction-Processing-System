"""Applies the ledger's decision to the payment: PENDING -> COMPLETED or DECLINED."""

from __future__ import annotations

import logging

from services.payment_service.app.models import (
    Payment,
    PaymentStatus,
    PaymentStatusChange,
    outbox,
    processed_events,
)
from services.payment_service.app.state_machine import InvalidTransitionError, ensure_transition
from shared.events import streams
from shared.events.bus import PermanentEventError
from shared.events.contracts import (
    LEDGER_TRANSACTION_POSTED,
    LEDGER_TRANSACTION_REJECTED,
    PAYMENT_COMPLETED,
    PAYMENT_DECLINED,
    LedgerTransactionPosted,
    LedgerTransactionRejected,
    PaymentCompleted,
    PaymentDeclined,
    PaymentKind,
    build_event,
    parse_payload,
)
from shared.events.envelope import EventEnvelope
from shared.events.outbox import add_to_outbox, mark_processed
from shared.utilities.app_factory import ServiceRuntime

logger = logging.getLogger(__name__)


async def handle_ledger_event(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    decision: LedgerTransactionPosted | LedgerTransactionRejected
    if event.event_type == LEDGER_TRANSACTION_POSTED:
        decision = parse_payload(event, LedgerTransactionPosted)
        target = PaymentStatus.COMPLETED
    elif event.event_type == LEDGER_TRANSACTION_REJECTED:
        decision = parse_payload(event, LedgerTransactionRejected)
        target = PaymentStatus.DECLINED
    else:
        return

    async with runtime.require_db().session_factory() as session, session.begin():
        if not await mark_processed(session, processed_events, event):
            return  # duplicate delivery: already applied
        # Row lock: an API read never sees a half-applied change, and two
        # instances cannot apply decisions to the same payment at once.
        payment = await session.get(Payment, decision.payment_id, with_for_update=True)
        if payment is None:
            raise PermanentEventError(f"the ledger decided unknown payment {decision.payment_id}")
        current = PaymentStatus(payment.status)
        if current is target:
            return
        try:
            ensure_transition(current, target)
        except InvalidTransitionError as exc:
            raise PermanentEventError(f"payment {payment.id}: {exc}") from exc

        parties = {
            "payment_id": payment.id,
            "kind": PaymentKind(payment.kind),
            "source_account_id": payment.source_account_id,
            "destination_account_id": payment.destination_account_id,
            "amount": payment.amount,
            "currency": payment.currency,
        }
        payment.status = target.value
        payment.ledger_transaction_id = decision.transaction_id
        if isinstance(decision, LedgerTransactionPosted):
            reason = f"posted by the ledger (transaction {decision.transaction_id})"
            outcome = build_event(
                PAYMENT_COMPLETED,
                PaymentCompleted(
                    **parties,
                    ledger_transaction_id=decision.transaction_id,
                    postings=decision.postings,
                ),
                source=runtime.settings.service_name,
            )
        else:
            payment.decline_reason = decision.reason.value
            payment.decline_detail = decision.detail
            reason = decision.detail
            outcome = build_event(
                PAYMENT_DECLINED,
                PaymentDeclined(**parties, reason=decision.reason, detail=decision.detail),
                source=runtime.settings.service_name,
            )
        session.add(
            PaymentStatusChange(
                payment_id=payment.id,
                from_status=current.value,
                to_status=target.value,
                reason=reason,
            )
        )
        await add_to_outbox(session, outbox, streams.PAYMENTS, outcome)
    runtime.notify_outbox()
    logger.info(
        "payment status changed",
        extra={"payment_id": str(decision.payment_id), "from": current, "to": target},
    )
