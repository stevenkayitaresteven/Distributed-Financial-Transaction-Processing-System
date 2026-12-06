"""API gateway settings: where each downstream service lives."""

from __future__ import annotations

from pydantic import Field

from shared.utilities.config import ServiceSettings


class GatewaySettings(ServiceSettings):
    account_service_url: str = "http://localhost:8001"
    payment_service_url: str = "http://localhost:8002"
    ledger_service_url: str = "http://localhost:8003"
    risk_service_url: str = "http://localhost:8004"
    settlement_service_url: str = "http://localhost:8005"
    notification_service_url: str = "http://localhost:8006"
    exchange_service_url: str = "http://localhost:8007"

    upstream_connect_timeout_seconds: float = Field(default=2.0, gt=0)
    upstream_timeout_seconds: float = Field(default=10.0, gt=0)

    # Host names the gateway answers to, comma-separated. Any other Host header
    # is refused, so a web page that points its own domain at this machine
    # (DNS rebinding) cannot reach the API through the owner's browser.
    allowed_hosts: str = "localhost,127.0.0.1,::1,api-gateway"

    def allowed_host_names(self) -> list[str]:
        return [name.strip().lower() for name in self.allowed_hosts.split(",") if name.strip()]

    def service_urls(self) -> dict[str, str]:
        urls = {
            "account-service": self.account_service_url,
            "payment-service": self.payment_service_url,
            "ledger-service": self.ledger_service_url,
            "risk-service": self.risk_service_url,
            "settlement-service": self.settlement_service_url,
            "notification-service": self.notification_service_url,
            "exchange-service": self.exchange_service_url,
        }
        return {name: url.rstrip("/") for name, url in urls.items()}
