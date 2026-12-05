"""The ledger's authorization rules (pure functions: no database needed)."""

import uuid

import pytest

from services.ledger_service.app.models import LedgerAccountKind, funding_account_id
from services.ledger_service.app.posting import AccountState, Rejection, plan_postings
from shared.events.contracts import DeclineReason, Direction


def account(balance: int, *, kind=LedgerAccountKind.CUSTOMER, currency="KRW") -> AccountState:
    return AccountState(account_id=uuid.uuid4(), kind=kind, currency=currency, balance=balance)


def test_the_briefs_transfer_debits_a_and_credits_b():
    a, b = account(1_000_000), account(200_000)
    postings = plan_postings(debit=a, credit=b, amount=100_000, currency="KRW")

    assert not isinstance(postings, Rejection)
    debit, credit = postings
    assert (debit.account_id, debit.direction, debit.amount) == (
        a.account_id,
        Direction.DEBIT,
        100_000,
    )
    assert (credit.account_id, credit.direction) == (b.account_id, Direction.CREDIT)
    assert debit.balance_after == 900_000
    assert credit.balance_after == 300_000
    # Double entry: what leaves one account is exactly what arrives in the other.
    assert debit.amount == credit.amount


def test_spending_the_exact_balance_is_allowed():
    postings = plan_postings(
        debit=account(100_000), credit=account(0), amount=100_000, currency="KRW"
    )
    assert not isinstance(postings, Rejection)
    assert postings[0].balance_after == 0


def test_a_customer_cannot_overdraw():
    decision = plan_postings(
        debit=account(99_999), credit=account(0), amount=100_000, currency="KRW"
    )
    assert isinstance(decision, Rejection)
    assert decision.reason is DeclineReason.INSUFFICIENT_FUNDS
    assert "₩99,999" in decision.detail and "₩100,000" in decision.detail


def test_the_system_funding_account_may_go_negative():
    funding = account(0, kind=LedgerAccountKind.SYSTEM)
    postings = plan_postings(debit=funding, credit=account(0), amount=1_000_000, currency="KRW")
    assert not isinstance(postings, Rejection)
    assert postings[0].balance_after == -1_000_000
    assert postings[1].balance_after == 1_000_000


def test_currency_must_match_both_accounts():
    decision = plan_postings(
        debit=account(1_000_000), credit=account(0, currency="USD"), amount=100, currency="KRW"
    )
    assert isinstance(decision, Rejection)
    assert decision.reason is DeclineReason.CURRENCY_MISMATCH


@pytest.mark.parametrize("amount", [0, -1])
def test_non_positive_amounts_are_programming_errors(amount):
    with pytest.raises(ValueError):
        plan_postings(debit=account(10), credit=account(0), amount=amount, currency="KRW")


def test_an_account_cannot_pay_itself():
    same = account(10)
    with pytest.raises(ValueError):
        plan_postings(debit=same, credit=same, amount=1, currency="KRW")


def test_funding_account_ids_are_stable_per_currency():
    assert funding_account_id("KRW") == funding_account_id("KRW")
    assert funding_account_id("KRW") != funding_account_id("USD")
