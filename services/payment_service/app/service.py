"""Payment intake: idempotency, account checks, and one atomic write.

Idempotency keys
----------------
Networks fail. A client that sent "transfer ₩100,000" and timed out cannot
know whether the transfer happened, so it must be able to retry safely. Every
POST carries an ``Idempotency-Key`` (e.g. a UUID the client generates once per
payment). The first request with a key creates the payment; any retry with
the same key and the same body returns that same payment instead of moving the
money again. The same key with a *different* body is refused: it is a client bug.

The key column is UNIQUE, so two concurrent retries cannot both insert: the
loser's INSERT fails and it returns the winner's payment.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from services.payment_service.app.accounts_client import AccountDirectory
from services.payment_service.app.intake import check_accounts, request_fingerprint
from services.payment_service.app.models import (
    Payment,
    PaymentStatus,
    PaymentStatusChange,
    outbox,
)
from shared.events import streams
from shared.events.contracts import (
    PAYMENT_CREATED,
    PAYMENT_DECLINED,
    PaymentCreated,
    PaymentDeclined,
    PaymentKind,
    build_event,
)
from shared.events.outbox import add_to_outbox
from shared.utilities.app_factory import ServiceRuntime


class UnknownAccountError(Exception):
    def __init__(self, field: str, account_id: UUID) -> None:
        super().__init__(f"{field}: account {account_id} does not exist")


class IdempotencyKeyReusedError(Exception):
    def __init__(self) -> None:
        super().__init__(
            "this Idempotency-Key was already used for a different request; "
            "use a new key for a new payment"
        )


@dataclass(frozen=True)
class PaymentOrder:
    """A validated request to move money, whatever endpoint it came from."""

    kind: PaymentKind
    source_account_id: UUID | None
    destination_account_id: UUID
    amount: int
    currency: str
    description: str | None
    request_body: dict[str, Any]  # as sent (JSON-ready), for the idempotency fingerprint


@dataclass(frozen=True)
class IntakeResult:
    payment: Payment
    replayed: bool  # True: an earlier request with the same Idempotency-Key created it


async def _find_replay(session: AsyncSession, key: str, fingerprint: str) -> Payment | None:
    async with session.begin():
        payment = await session.scalar(select(Payment).where(Payment.idempotency_key == key))
    if payment is not None and payment.request_fingerprint != fingerprint:
        raise IdempotencyKeyReusedError()
    return payment


async def initiate_payment(
    *,
    session: AsyncSession,
    accounts: AccountDirectory,
    runtime: ServiceRuntime,
    order: PaymentOrder,
    idempotency_key: str,
) -> IntakeResult:
    fingerprint = request_fingerprint(order.kind.value, order.request_body)
    existing = await _find_replay(session, idempotency_key, fingerprint)
    if existing is not None:
        return IntakeResult(payment=existing, replayed=True)

    # Verify the accounts exist (before opening a DB transaction: never hold one
    # open while waiting on the network).
    destination = await accounts.get(order.destination_account_id)
    if destination is None:
        field = "account_id" if order.kind is PaymentKind.DEPOSIT else "destination_account_id"
        raise UnknownAccountError(field, order.destination_account_id)
    source = None
    if order.source_account_id is not None:
        source = await accounts.get(order.source_account_id)
        if source is None:
            raise UnknownAccountError("source_account_id", order.source_account_id)
    decline = check_accounts(currency=order.currency, destination=destination, source=source)

    payment = Payment(
        id=uuid4(),
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
        kind=order.kind.value,
        status=(PaymentStatus.DECLINED if decline else PaymentStatus.PENDING).value,
        source_account_id=order.source_account_id,
        destination_account_id=order.destination_account_id,
        amount=order.amount,
        currency=order.currency,
        description=order.description,
        decline_reason=decline.reason.value if decline else None,
        decline_detail=decline.detail if decline else None,
    )
    source_service = runtime.settings.service_name
    parties = {
        "payment_id": payment.id,
        "kind": order.kind,
        "source_account_id": order.source_account_id,
        "destination_account_id": order.destination_account_id,
        "amount": order.amount,
        "currency": order.currency,
    }
    if decline is None:
        event = build_event(PAYMENT_CREATED, PaymentCreated(**parties), source=source_service)
    else:
        event = build_event(
            PAYMENT_DECLINED,
            PaymentDeclined(**parties, reason=decline.reason, detail=decline.detail),
            source=source_service,
        )

    try:
        # One transaction: the payment, its first history entry and its event.
        async with session.begin():
            session.add(payment)
            await session.flush()
            session.add(
                PaymentStatusChange(
                    payment_id=payment.id,
                    from_status=None,
                    to_status=payment.status,
                    reason=decline.detail if decline else "accepted; sent to the ledger",
                )
            )
            await add_to_outbox(session, outbox, streams.PAYMENTS, event)
    except IntegrityError:
        # A concurrent request with the same key committed first: replay it.
        existing = await _find_replay(session, idempotency_key, fingerprint)
        if existing is not None:
            return IntakeResult(payment=existing, replayed=True)
        raise
    runtime.notify_outbox()
    return IntakeResult(payment=payment, replayed=False)
