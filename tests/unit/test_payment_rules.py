"""Payment intake rules and the payment state machine."""

import uuid

import pytest

from services.payment_service.app.intake import (
    AccountSnapshot,
    check_accounts,
    request_fingerprint,
)
from services.payment_service.app.models import PaymentStatus
from services.payment_service.app.state_machine import (
    INITIAL_STATES,
    InvalidTransitionError,
    ensure_transition,
    is_terminal,
)
from shared.events.contracts import DeclineReason


def snapshot(status="ACTIVE", currency="KRW") -> AccountSnapshot:
    return AccountSnapshot(id=uuid.uuid4(), currency=currency, status=status)


# -- state machine ---------------------------------------------------------------------


@pytest.mark.parametrize("target", [PaymentStatus.COMPLETED, PaymentStatus.DECLINED])
def test_pending_payments_complete_or_decline(target):
    ensure_transition(PaymentStatus.PENDING, target)  # does not raise


@pytest.mark.parametrize("terminal", [PaymentStatus.COMPLETED, PaymentStatus.DECLINED])
@pytest.mark.parametrize("target", list(PaymentStatus))
def test_terminal_states_never_change(terminal, target):
    assert is_terminal(terminal)
    with pytest.raises(InvalidTransitionError):
        ensure_transition(terminal, target)


def test_payments_never_start_completed():
    assert PaymentStatus.COMPLETED not in INITIAL_STATES
    assert not is_terminal(PaymentStatus.PENDING)


# -- intake checks -------------------------------------------------------------------


def test_active_accounts_in_the_payment_currency_pass():
    assert check_accounts(currency="KRW", source=snapshot(), destination=snapshot()) is None


def test_deposits_have_no_source_account():
    assert check_accounts(currency="KRW", source=None, destination=snapshot()) is None


@pytest.mark.parametrize("role", ["source", "destination"])
@pytest.mark.parametrize("status", ["FROZEN", "CLOSED"])
def test_inactive_accounts_are_declined(role, status):
    accounts = {"source": snapshot(), "destination": snapshot()}
    accounts[role] = snapshot(status=status)
    decline = check_accounts(currency="KRW", **accounts)
    assert decline is not None
    assert decline.reason is DeclineReason.ACCOUNT_NOT_ACTIVE
    assert role in decline.detail and status in decline.detail


def test_currency_must_match_the_accounts():
    decline = check_accounts(
        currency="KRW", source=snapshot(), destination=snapshot(currency="USD")
    )
    assert decline is not None
    assert decline.reason is DeclineReason.CURRENCY_MISMATCH


# -- idempotency fingerprints -------------------------------------------------------


def test_fingerprint_ignores_key_order_but_not_values():
    body = {"amount": 100_000, "currency": "KRW", "source_account_id": "a"}
    reordered = dict(reversed(list(body.items())))
    assert request_fingerprint("TRANSFER", body) == request_fingerprint("TRANSFER", reordered)
    assert request_fingerprint("TRANSFER", body) != request_fingerprint(
        "TRANSFER", {**body, "amount": 100_001}
    )


def test_fingerprint_depends_on_the_kind_of_payment():
    body = {"amount": 1, "currency": "KRW"}
    assert request_fingerprint("TRANSFER", body) != request_fingerprint("DEPOSIT", body)
