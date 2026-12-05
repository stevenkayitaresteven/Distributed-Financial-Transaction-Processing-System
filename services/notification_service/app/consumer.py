"""payment.completed / payment.declined -> notify the account holders."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.dialects.postgresql import insert as pg_insert

from services.notification_service.app import messages
from services.notification_service.app.models import Notification
from shared.events.contracts import (
    PAYMENT_COMPLETED,
    PAYMENT_DECLINED,
    PaymentCompleted,
    PaymentDeclined,
    parse_payload,
)
from shared.events.envelope import EventEnvelope
from shared.utilities.app_factory import ServiceRuntime

logger = logging.getLogger(__name__)


async def handle_payment_event(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    if event.event_type == PAYMENT_COMPLETED:
        payment = parse_payload(event, PaymentCompleted)
        drafts = messages.for_completed(payment)
    elif event.event_type == PAYMENT_DECLINED:
        payment = parse_payload(event, PaymentDeclined)
        drafts = messages.for_declined(payment)
    else:
        return  # payment.created: nothing to tell anyone yet

    async with runtime.require_db().session_factory() as session, session.begin():
        inserted = await session.execute(
            pg_insert(Notification)
            .values(
                [
                    {
                        "id": uuid.uuid4(),
                        "event_id": event.event_id,
                        "payment_id": payment.payment_id,
                        "account_id": draft.account_id,
                        "kind": draft.kind.value,
                        "amount": draft.amount,
                        "currency": draft.currency,
                        "balance_after": draft.balance_after,
                        "message": draft.message,
                    }
                    for draft in drafts
                ]
            )
            # A redelivered event inserts nothing: nobody is notified twice.
            .on_conflict_do_nothing(index_elements=["event_id", "account_id"])
            .returning(Notification.account_id, Notification.kind, Notification.message)
        )
        delivered = inserted.all()

    # Delivery is simulated by a log line in Phase 2; signed webhooks come later.
    for account_id, kind, message in delivered:
        logger.info(
            "notification delivered",
            extra={"account_id": str(account_id), "kind": kind, "text": message},
        )
