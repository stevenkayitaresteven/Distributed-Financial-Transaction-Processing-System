"""Event contracts: the payloads services exchange over Redis Streams.

Producers and consumers import the same models, so a renamed or retyped field
fails in tests instead of silently corrupting data in another service.

Contracts are *tolerant readers*: unknown fields are ignored, so a producer can
add a field without breaking consumers that have not been redeployed yet.
Removing or changing a field needs a new ``event_version``.

The happy path of a transfer, one arrow per event:

    payment-service --payment.created-----------> ledger-service
    ledger-service  --ledger.transaction.posted--> payment-service
    payment-service --payment.completed---------> notification-service, risk-service
    notification-service --notification.sent----> (observers: event log, later webhooks)

In parallel, risk-service scores every payment.created and publishes
risk.assessed. In shadow mode (Phase 3a) that score is recorded and shown, but
it never blocks a payment.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError

from shared.events.bus import PermanentEventError
from shared.events.envelope import EventEnvelope
from shared.schemas.money import Amount, CurrencyCode
from shared.utilities.logging_config import request_id_ctx

# -- event types --------------------------------------------------------------------

ACCOUNT_OPENED = "account.opened"
PAYMENT_CREATED = "payment.created"
PAYMENT_COMPLETED = "payment.completed"
PAYMENT_DECLINED = "payment.declined"
LEDGER_TRANSACTION_POSTED = "ledger.transaction.posted"
LEDGER_TRANSACTION_REJECTED = "ledger.transaction.rejected"
RISK_ASSESSED = "risk.assessed"
NOTIFICATION_SENT = "notification.sent"


class PaymentKind(StrEnum):
    TRANSFER = "TRANSFER"  # customer account -> customer account
    DEPOSIT = "DEPOSIT"  # money entering the system from outside, e.g. a bank top-up


class Direction(StrEnum):
    DEBIT = "DEBIT"  # money leaves the account
    CREDIT = "CREDIT"  # money arrives in the account


class DeclineReason(StrEnum):
    INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
    ACCOUNT_NOT_ACTIVE = "ACCOUNT_NOT_ACTIVE"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"


# -- payloads -----------------------------------------------------------------------


class _Contract(BaseModel):
    model_config = ConfigDict(frozen=True)  # extra fields are ignored: tolerant reader


class AccountOpened(_Contract):
    account_id: UUID
    currency: CurrencyCode


class PaymentCreated(_Contract):
    """A payment passed intake checks; the ledger must now authorize and post it."""

    payment_id: UUID
    kind: PaymentKind
    source_account_id: UUID | None  # None for a deposit: the money comes from outside
    destination_account_id: UUID
    amount: Amount
    currency: CurrencyCode


class PostingLine(_Contract):
    account_id: UUID
    direction: Direction
    amount: Amount
    balance_after: int


class LedgerTransactionPosted(_Contract):
    payment_id: UUID
    transaction_id: UUID
    postings: list[PostingLine]


class LedgerTransactionRejected(_Contract):
    payment_id: UUID
    transaction_id: UUID
    reason: DeclineReason
    detail: str


class PaymentOutcome(_Contract):
    payment_id: UUID
    kind: PaymentKind
    source_account_id: UUID | None
    destination_account_id: UUID
    amount: Amount
    currency: CurrencyCode


class PaymentCompleted(PaymentOutcome):
    ledger_transaction_id: UUID
    postings: list[PostingLine]


class PaymentDeclined(PaymentOutcome):
    reason: DeclineReason
    detail: str


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class RiskAssessed(_Contract):
    payment_id: UUID
    score: float  # 0..1
    level: RiskLevel
    rules: list[str]  # codes of the rules that fired, strongest first
    recommendation: str
    model_version: str
    shadow_mode: bool  # True: recorded only; the payment was not held or blocked


class NotificationSent(_Contract):
    notification_id: UUID
    payment_id: UUID
    account_id: UUID
    kind: str
    amount: int
    currency: str


# -- helpers ------------------------------------------------------------------------

ContractT = TypeVar("ContractT", bound=BaseModel)


def build_event(event_type: str, payload: BaseModel, *, source: str) -> EventEnvelope:
    """Wrap a payload in an envelope, correlated with the current request or event."""
    return EventEnvelope(
        event_type=event_type,
        source=source,
        correlation_id=request_id_ctx.get(),
        payload=payload.model_dump(mode="json"),
    )


def parse_payload(event: EventEnvelope, model: type[ContractT]) -> ContractT:
    """Validate an event's payload; a payload that breaks its contract is dead-lettered."""
    try:
        return model.model_validate(event.payload)
    except ValidationError as exc:
        raise PermanentEventError(
            f"{event.event_type} payload does not match {model.__name__}: "
            f"{exc.error_count()} validation error(s)"
        ) from exc
