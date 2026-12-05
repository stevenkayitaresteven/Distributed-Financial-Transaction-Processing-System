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

from services.ledger_service.app.models import LedgerAccountKind, TransactionKind
from shared.events.contracts import (
    DeclineReason,
    Direction,
    ExchangeActivityKind,
    PostingLine,
)
from shared.schemas.ledger_accounts import MovementRole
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


# -- Phase 4: exchange activity -----------------------------------------------------------
#
# An exchange wallet is mirrored by an EXTERNAL account per asset. Each movement
# the exchange reports becomes one balanced transaction between that wallet
# and a SYSTEM contra account for the movement's role (opening balance,
# transfers, trading, fees), so every asset still sums to exactly zero:
#
#     buy 0.01 BTC for 650 USDT, fee 0.00001 BTC
#       BTC   wallet  CREDIT 0.01000000   <- BTC   trading  DEBIT
#       USDT  wallet  DEBIT  650.00000000 -> USDT  trading  CREDIT
#       BTC   wallet  DEBIT  0.00001000   -> BTC   fees     CREDIT
#
# Nothing is declined: the exchange has already done it. If a wallet goes
# below zero, the books are missing something, and reconciliation shows it.

_ACTIVITY_KINDS = {
    ExchangeActivityKind.OPENING_BALANCE: TransactionKind.EXCHANGE_OPENING,
    ExchangeActivityKind.DEPOSIT: TransactionKind.EXCHANGE_DEPOSIT,
    ExchangeActivityKind.WITHDRAWAL: TransactionKind.EXCHANGE_WITHDRAWAL,
    ExchangeActivityKind.TRADE: TransactionKind.EXCHANGE_TRADE,
}


def external_transaction_kind(
    activity: ExchangeActivityKind, role: MovementRole
) -> TransactionKind:
    if role is MovementRole.FEE:
        return TransactionKind.EXCHANGE_FEE
    return _ACTIVITY_KINDS[activity]


def external_leg_reference(reference: str, index: int, role: MovementRole, asset: str) -> str:
    """The unique reference of one leg (one movement) of an exchange record."""
    return f"{reference}:{index}:{role.value}:{asset}"


def plan_external_leg(
    *, wallet: AccountState, contra: AccountState, amount: int
) -> list[PostingLine]:
    """The two postings recording a signed ``amount`` of change in ``wallet``.

    Positive: the wallet grew, so CREDIT it and DEBIT the contra account.
    Negative: the wallet shrank, so DEBIT it and CREDIT the contra account.
    """
    if amount == 0:
        raise ValueError("a movement of zero moves nothing")
    if wallet.account_id == contra.account_id:
        raise ValueError("a wallet cannot be its own contra account")
    if wallet.currency != contra.currency:
        raise ValueError(f"wallet holds {wallet.currency}; contra holds {contra.currency}")
    size = abs(amount)
    debit, credit = (contra, wallet) if amount > 0 else (wallet, contra)
    return [
        PostingLine(
            account_id=debit.account_id,
            direction=Direction.DEBIT,
            amount=size,
            balance_after=debit.balance - size,
        ),
        PostingLine(
            account_id=credit.account_id,
            direction=Direction.CREDIT,
            amount=size,
            balance_after=credit.balance + size,
        ),
    ]
