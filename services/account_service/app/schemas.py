"""Account Service API contracts."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from services.account_service.app.models import AccountStatus
from shared.schemas.money import CurrencyCode


class AccountCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    owner_name: str = Field(min_length=1, max_length=200, examples=["Account A"])
    currency: CurrencyCode = Field(default="KRW", examples=["KRW"])


class AccountStatusUpdate(BaseModel):
    """Freeze or unfreeze an account. A frozen account can neither send nor receive."""

    model_config = ConfigDict(extra="forbid")

    status: AccountStatus = Field(examples=["FROZEN"])


class AccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_name: str
    currency: str
    status: AccountStatus
    created_at: datetime
    updated_at: datetime


class AccountPage(BaseModel):
    items: list[AccountRead]
    total: int  # matching the filters, across all pages
    limit: int
    offset: int
