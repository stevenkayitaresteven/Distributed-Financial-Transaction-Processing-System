"""Ledger Service API contracts."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from services.ledger_service.app.models import LedgerAccountKind, TransactionKind, TransactionStatus
from shared.events.contracts import DeclineReason, Direction


class BalanceRead(BaseModel):
    account_id: UUID
    kind: LedgerAccountKind
    currency: str  # an ISO currency, or an exchange asset (BTC, USDT...)
    label: str | None  # system and exchange accounts are named; customer accounts are not
    balance: int
    last_posting_id: int | None
    as_of: datetime | None  # time of the newest posting; None before the first one


class CurrencyHoldings(BaseModel):
    """Money held for customers in one currency, and where it came from.

    Deposits are the only way money enters the system, so customer funds always
    equal net external funding: one more consequence of double entry.
    """

    currency: str
    customer_balance: int
    customer_accounts: int
    external_funding: int  # net deposits: minus the SYSTEM funding account's balance
    # Phase 4: held at an exchange, as mirrored from its reports (EXTERNAL accounts).
    exchange_balance: int
    exchange_accounts: int


class BalancePage(BaseModel):
    items: list[BalanceRead]
    totals: list[CurrencyHoldings]  # across all accounts, not only this page
    total: int
    limit: int
    offset: int


class PostingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    transaction_id: UUID
    account_id: UUID
    direction: Direction
    amount: int
    balance_after: int
    created_at: datetime


class StatementLine(PostingRead):
    payment_id: UUID | None  # a payment's posting...
    reference: str | None  # ...or an exchange record's (exactly one is set)
    kind: TransactionKind
    description: str | None
    occurred_at: datetime | None


class Statement(BaseModel):
    account_id: UUID
    currency: str
    items: list[StatementLine]  # newest first
    limit: int
    offset: int


class TransactionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    payment_id: UUID | None
    reference: str | None  # exchange activity: e.g. binance:1a2b3c4d:trade:BTCUSDT:42:0:TRADE:BTC
    kind: TransactionKind
    status: TransactionStatus
    amount: int
    currency: str
    reject_reason: DeclineReason | None
    reject_detail: str | None
    description: str | None
    occurred_at: datetime | None  # when it happened at the exchange
    created_at: datetime
    postings: list[PostingRead]


class TransactionPage(BaseModel):
    items: list[TransactionRead]  # newest first, each with its postings
    total: int
    limit: int
    offset: int


class LedgerSummaryRow(BaseModel):
    currency: str
    kind: TransactionKind
    status: TransactionStatus
    transactions: int
    amount: int


class LedgerSummary(BaseModel):
    """Counts and amounts per (currency, kind, status), for reconciliation
    against payment-service."""

    items: list[LedgerSummaryRow]


class CurrencyTotals(BaseModel):
    currency: str
    total_debits: int
    total_credits: int
    postings: int
    balanced: bool


class RunningBalanceMismatch(BaseModel):
    account_id: UUID
    recorded_balance: int  # balance_after of the newest posting
    computed_balance: int  # SUM(credits) - SUM(debits)


class TrialBalance(BaseModel):
    """Proof the books are consistent: debits equal credits in every currency,
    and every account's recorded balance equals the sum of its postings."""

    balanced: bool
    currencies: list[CurrencyTotals]
    accounts_checked: int
    mismatches: list[RunningBalanceMismatch]
