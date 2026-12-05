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
