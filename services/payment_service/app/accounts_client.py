"""Synchronous lookups in account-service ("verify that Account A exists").

Service-to-service calls go directly to account-service on the internal
network, not back through the gateway, and carry the request ID.
"""

from __future__ import annotations

from uuid import UUID

import httpx

from services.payment_service.app.intake import AccountSnapshot
from shared.utilities.app_factory import DependencyUnavailableError
from shared.utilities.logging_config import request_id_ctx


class AccountDirectory:
    def __init__(self, client: httpx.AsyncClient, base_url: str) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")

    async def get(self, account_id: UUID) -> AccountSnapshot | None:
        """The account, or None if it does not exist. Raises when account-service is down."""
        try:
            response = await self._client.get(
                f"{self._base_url}/v1/accounts/{account_id}",
                headers={"x-request-id": request_id_ctx.get() or ""},
            )
        except httpx.TransportError as exc:  # includes timeouts
            raise DependencyUnavailableError(f"account-service unreachable: {exc}") from exc
        if response.status_code == 404:
            return None
        if response.status_code >= 500:
            raise DependencyUnavailableError(f"account-service returned {response.status_code}")
        response.raise_for_status()
        body = response.json()
        return AccountSnapshot(
            id=UUID(body["id"]), currency=body["currency"], status=body["status"]
        )
