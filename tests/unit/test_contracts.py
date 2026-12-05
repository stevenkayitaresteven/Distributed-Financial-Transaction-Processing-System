"""Event contracts, money amounts and notification texts."""

import uuid

import pytest
from pydantic import BaseModel, ValidationError

from services.notification_service.app import messages
from services.notification_service.app.models import NotificationKind
from shared.events.bus import PermanentEventError
from shared.events.contracts import (
    PAYMENT_CREATED,
    DeclineReason,
    Direction,
    PaymentCompleted,
    PaymentCreated,
    PaymentDeclined,
    PaymentKind,
    PostingLine,
    build_event,
    parse_payload,
)
from shared.schemas.money import Amount, format_amount
from shared.utilities.logging_config import request_id_ctx


def created(**overrides) -> PaymentCreated:
    fields = {
        "payment_id": uuid.uuid4(),
        "kind": PaymentKind.TRANSFER,
        "source_account_id": uuid.uuid4(),
        "destination_account_id": uuid.uuid4(),
        "amount": 100_000,
        "currency": "KRW",
    }
    return PaymentCreated(**{**fields, **overrides})


def test_events_round_trip_through_their_contract():
    payment = created()
    event = build_event(PAYMENT_CREATED, payment, source="payment-service")
    assert event.payload["amount"] == 100_000
    assert parse_payload(event, PaymentCreated) == payment


def test_events_carry_the_current_request_id():
    token = request_id_ctx.set("req-123")
    try:
        event = build_event(PAYMENT_CREATED, created(), source="payment-service")
    finally:
        request_id_ctx.reset(token)
    assert event.correlation_id == "req-123"


def test_a_payload_that_breaks_its_contract_is_a_permanent_failure():
    event = build_event(PAYMENT_CREATED, created(), source="payment-service")
    broken = event.model_copy(update={"payload": {**event.payload, "amount": "lots"}})
    with pytest.raises(PermanentEventError, match="PaymentCreated"):
        parse_payload(broken, PaymentCreated)


def test_unknown_payload_fields_are_ignored():
    event = build_event(PAYMENT_CREATED, created(), source="payment-service")
    newer = event.model_copy(update={"payload": {**event.payload, "added_in_v2": True}})
    parse_payload(newer, PaymentCreated)  # tolerant reader: does not raise


class Money(BaseModel):
    amount: Amount


@pytest.mark.parametrize("value", [100.0, "100", 0, -5, 10**15 + 1, True])
def test_amounts_must_be_positive_integers(value):
    with pytest.raises(ValidationError):
        Money(amount=value)


@pytest.mark.parametrize(
    ("minor", "currency", "text"),
    [
        (100_000, "KRW", "₩100,000"),
        (1_000_000, "KRW", "₩1,000,000"),
        (1234, "USD", "$12.34"),
        (5, "EUR", "€0.05"),
        (-1_000_000, "KRW", "-₩1,000,000"),
    ],
)
def test_amounts_are_formatted_in_major_units(minor, currency, text):
    assert format_amount(minor, currency) == text


# -- notification texts ----------------------------------------------------------------


def test_a_completed_transfer_notifies_both_parties_with_their_new_balances():
    a, b = uuid.uuid4(), uuid.uuid4()
    completed = PaymentCompleted(
        payment_id=uuid.uuid4(),
        kind=PaymentKind.TRANSFER,
        source_account_id=a,
        destination_account_id=b,
        amount=100_000,
        currency="KRW",
        ledger_transaction_id=uuid.uuid4(),
        postings=[
            PostingLine(
                account_id=a, direction=Direction.DEBIT, amount=100_000, balance_after=900_000
            ),
            PostingLine(
                account_id=b, direction=Direction.CREDIT, amount=100_000, balance_after=300_000
            ),
        ],
    )
    sent, received = messages.for_completed(completed)
    assert (sent.account_id, sent.kind, sent.balance_after) == (
        a,
        NotificationKind.PAYMENT_SENT,
        900_000,
    )
    assert "You sent ₩100,000" in sent.message and "New balance: ₩900,000" in sent.message
    assert (received.account_id, received.kind) == (b, NotificationKind.PAYMENT_RECEIVED)
    assert "New balance: ₩300,000" in received.message


def test_a_decline_notifies_only_the_payer():
    payer = uuid.uuid4()
    declined = PaymentDeclined(
        payment_id=uuid.uuid4(),
        kind=PaymentKind.TRANSFER,
        source_account_id=payer,
        destination_account_id=uuid.uuid4(),
        amount=100_000,
        currency="KRW",
        reason=DeclineReason.INSUFFICIENT_FUNDS,
        detail="balance ₩0 is less than ₩100,000",
    )
    [notice] = messages.for_declined(declined)
    assert notice.account_id == payer
    assert notice.message == "Your transfer of ₩100,000 was declined: insufficient funds."
