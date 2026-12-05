"""ledger.external.posted -> mark the Binance record (or the opening balance) POSTED."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import update

from services.exchange_service.app.activity import opening_reference
from services.exchange_service.app.models import (
    Connection,
    Deposit,
    LedgerStatus,
    OpeningStatus,
    Trade,
    Withdrawal,
    processed_events,
)
from shared.events.contracts import LEDGER_EXTERNAL_POSTED, LedgerExternalPosted, parse_payload
from shared.events.envelope import EventEnvelope
from shared.events.outbox import mark_processed
from shared.utilities.app_factory import ServiceRuntime

logger = logging.getLogger(__name__)


async def handle_ledger_event(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    if event.event_type != LEDGER_EXTERNAL_POSTED:
        return  # payment decisions are payment-service's business
    posted = parse_payload(event, LedgerExternalPosted)
    now = datetime.now(UTC)
    matched = 0
    async with runtime.require_db().session_factory() as session, session.begin():
        if not await mark_processed(session, processed_events, event):
            return
        if posted.reference == opening_reference(posted.connection_id):
            result = await session.execute(
                update(Connection)
                .where(
                    Connection.id == posted.connection_id,
                    Connection.opening_status == OpeningStatus.QUEUED.value,
                )
                .values(opening_status=OpeningStatus.POSTED.value)
            )
            matched += result.rowcount
        else:
            for model in (Trade, Deposit, Withdrawal):
                result = await session.execute(
                    update(model)
                    .where(
                        model.connection_id == posted.connection_id,
                        model.reference == posted.reference,
                        model.ledger_status == LedgerStatus.QUEUED.value,
                    )
                    .values(ledger_status=LedgerStatus.POSTED.value, posted_at=now)
                )
                matched += result.rowcount
    if not matched:
        # A repeat reply, or a record of a connection that was re-baselined: harmless.
        logger.info("ledger reply matched nothing queued", extra={"reference": posted.reference})
    reconciler = runtime.resources.get("reconciler")
    if reconciler is not None:
        reconciler.request()
