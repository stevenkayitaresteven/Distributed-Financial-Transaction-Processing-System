"""Ledger Service API contracts."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from services.ledger_service.app.models import LedgerAccountKind, TransactionStatus
from shared.events.contracts import DeclineReason, Direction, PaymentKind


class BalanceRead(BaseModel):
    account_id: UUID
    kind: LedgerAccountKind
    currency: str
    balance: int
    last_posting_id: int | None
    as_of: datetime | None  # time of the newest posting; None before the first one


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
    payment_id: UUID
    kind: PaymentKind


class Statement(BaseModel):
    account_id: UUID
    currency: str
    items: list[StatementLine]  # newest first
    limit: int
    offset: int


class TransactionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    payment_id: UUID
    kind: PaymentKind
    status: TransactionStatus
    amount: int
    currency: str
    reject_reason: DeclineReason | None
    reject_detail: str | None
    created_at: datetime
    postings: list[PostingRead]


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
