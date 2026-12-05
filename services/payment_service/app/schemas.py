"""Payment Service API contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from services.payment_service.app.models import PaymentStatus
from shared.events.contracts import DeclineReason, PaymentKind
from shared.schemas.money import Amount, CurrencyCode


class TransferCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_account_id: UUID
    destination_account_id: UUID
    amount: Amount
    currency: CurrencyCode = Field(examples=["KRW"])
    description: str | None = Field(default=None, max_length=140, examples=["Rent for March"])

    @model_validator(mode="after")
    def accounts_differ(self) -> Self:
        if self.source_account_id == self.destination_account_id:
            raise ValueError("source_account_id and destination_account_id must differ")
        return self


class DepositCreate(BaseModel):
    """Money entering the system from outside (e.g. a bank top-up) into one account."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    account_id: UUID
    amount: Amount
    currency: CurrencyCode = Field(examples=["KRW"])
    description: str | None = Field(default=None, max_length=140)


class PaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: PaymentKind
    status: PaymentStatus
    source_account_id: UUID | None
    destination_account_id: UUID
    amount: int
    currency: str
    description: str | None
    decline_reason: DeclineReason | None
    decline_detail: str | None
    ledger_transaction_id: UUID | None
    created_at: datetime
    updated_at: datetime


class StatusChangeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_status: PaymentStatus | None
    to_status: PaymentStatus
    reason: str | None
    occurred_at: datetime


class PaymentDetail(PaymentRead):
    history: list[StatusChangeRead]


class PaymentPage(BaseModel):
    items: list[PaymentRead]
    limit: int
    offset: int


# -- statistics (GET /v1/payments/stats) ---------------------------------------------


class StatusTotal(BaseModel):
    status: PaymentStatus
    kind: PaymentKind
    currency: str
    payments: int
    amount: int


class SeriesPoint(BaseModel):
    bucket_start: datetime  # UTC
    payments: int = 0
    completed: int = 0
    declined: int = 0
    pending: int = 0
    transfers: int = 0
    deposits: int = 0
    completed_amount: dict[str, int] = Field(default_factory=dict)  # currency -> minor units
    latency_p50_ms: float | None = None
    latency_p95_ms: float | None = None


class LatencySummary(BaseModel):
    """Time from a payment's creation until the ledger's decision was applied."""

    samples: int
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    max_ms: float | None


class DeclineReasonCount(BaseModel):
    reason: str
    payments: int


class AccountActivity(BaseModel):
    account_id: UUID
    currency: str
    payments: int  # completed payments where the account sent or received
    amount: int


class AmountBand(BaseModel):
    currency: str
    magnitude: int  # amounts in [10^magnitude, 10^(magnitude+1)) minor units
    payments: int


class PaymentStats(BaseModel):
    generated_at: datetime
    window_start: datetime
    window_end: datetime
    bucket: str
    totals: list[StatusTotal]  # all time
    window_totals: list[StatusTotal]
    series: list[SeriesPoint]  # every bucket in the window, oldest first, gaps filled
    latency: LatencySummary
    decline_reasons: list[DeclineReasonCount]
    top_accounts: list[AccountActivity]
    amount_histogram: list[AmountBand]
