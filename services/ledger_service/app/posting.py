"""The ledger's authorization and posting rules, as pure functions (no I/O).

Sign convention
---------------
balance = SUM(credits) - SUM(debits), for every account.

* A transfer A -> B DEBITs A and CREDITs B by the same amount.
* A deposit CREDITs the customer and DEBITs the system external-funding
  account. That account's balance therefore goes negative: it is minus the
  money that entered the system from outside.

So, in every currency, the sum of all balances is always exactly zero. That
is what double-entry bookkeeping buys: money is only ever *moved*, never
created or destroyed by a bug.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from services.ledger_service.app.models import LedgerAccountKind
from shared.events.contracts import DeclineReason, Direction, PostingLine
from shared.schemas.money import format_amount


@dataclass(frozen=True)
class AccountState:
    """An account as read under its row lock: what the decision is based on."""

    account_id: UUID
    kind: LedgerAccountKind
    currency: str
    balance: int


@dataclass(frozen=True)
class Rejection:
    reason: DeclineReason
    detail: str


def plan_postings(
    *, debit: AccountState, credit: AccountState, amount: int, currency: str
) -> list[PostingLine] | Rejection:
    """Authorize moving ``amount`` from ``debit`` to ``credit``.

    Returns the two postings to write, or the reason the payment is declined.
    """
    if amount <= 0:
        raise ValueError(f"amount must be positive, got {amount}")
    if debit.account_id == credit.account_id:
        raise ValueError("an account cannot pay itself")

    for side in (debit, credit):
        if side.currency != currency:
            return Rejection(
                DeclineReason.CURRENCY_MISMATCH,
                f"account {side.account_id} holds {side.currency}; the payment is in {currency}",
            )
    # Customers cannot overdraw. System accounts can: their balance is the
    # mirror image of money held by customers.
    if debit.kind is LedgerAccountKind.CUSTOMER and debit.balance < amount:
        return Rejection(
            DeclineReason.INSUFFICIENT_FUNDS,
            f"balance {format_amount(debit.balance, currency)} is less than "
            f"{format_amount(amount, currency)}",
        )
    return [
        PostingLine(
            account_id=debit.account_id,
            direction=Direction.DEBIT,
            amount=amount,
            balance_after=debit.balance - amount,
        ),
        PostingLine(
            account_id=credit.account_id,
            direction=Direction.CREDIT,
            amount=amount,
            balance_after=credit.balance + amount,
        ),
    ]
