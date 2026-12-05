"""payment.completed / payment.declined -> notify the account holders.

Each delivered notification is also announced as ``notification.sent`` (through
the outbox, in the same transaction), so the event log shows the whole journey
of a payment, ending with the people it concerns being told.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.dialects.postgresql import insert as pg_insert

from services.notification_service.app import messages
from services.notification_service.app.models import Notification, outbox
from shared.events import streams
from shared.events.contracts import (
    NOTIFICATION_SENT,
    PAYMENT_COMPLETED,
    PAYMENT_DECLINED,
    NotificationSent,
    PaymentCompleted,
    PaymentDeclined,
    build_event,
    parse_payload,
)
from shared.events.envelope import EventEnvelope
from shared.events.outbox import add_to_outbox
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
            .returning(
                Notification.id,
                Notification.account_id,
                Notification.kind,
                Notification.amount,
                Notification.currency,
                Notification.message,
            )
        )
        delivered = inserted.all()
        for row in delivered:
            await add_to_outbox(
                session,
                outbox,
                streams.NOTIFICATIONS,
                build_event(
                    NOTIFICATION_SENT,
                    NotificationSent(
                        notification_id=row.id,
                        payment_id=payment.payment_id,
                        account_id=row.account_id,
                        kind=row.kind,
                        amount=row.amount,
                        currency=row.currency,
                    ),
                    source=runtime.settings.service_name,
                ),
            )
    if delivered:
        runtime.notify_outbox()

    # Delivery is simulated by a log line in Phase 2; signed webhooks come later.
    for row in delivered:
        logger.info(
            "notification delivered",
            extra={"account_id": str(row.account_id), "kind": row.kind, "text": row.message},
        )
