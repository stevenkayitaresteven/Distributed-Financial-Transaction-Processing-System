"""Payment Service settings."""

from __future__ import annotations

from pydantic import Field

from shared.utilities.config import ServiceSettings


class PaymentSettings(ServiceSettings):
    # Called synchronously at intake to verify the accounts.
    account_service_url: str = "http://localhost:8001"
    account_service_timeout_seconds: float = Field(default=3.0, gt=0)
