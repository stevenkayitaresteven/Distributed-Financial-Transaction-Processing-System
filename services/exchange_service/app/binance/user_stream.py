"""The account's user data stream, over Binance's WebSocket API.

Binance pushes an event the moment the account changes (an order fills, a
deposit is credited...). DFTPS does not book anything from these events:
they are only a *doorbell* that makes the sync engine run a REST sync now
instead of at its next interval. REST stays the single source of truth, so a
missed, duplicated or reordered push can never corrupt the books; it can only
delay them until the next scheduled sync.

Protocol (WebSocket API, ``userDataStream.subscribe.signature``):

* connect to ``wss://ws-api.binance.com:443/ws-api/v3`` (testnet:
  ``wss://ws-api.testnet.binance.vision/ws-api/v3``);
* subscribe with ``apiKey``, ``timestamp`` and a signature over those
  parameters sorted by name (made by the signer: Ed25519 or HMAC);
* events then arrive as ``{"subscriptionId": 0, "event": {"e": "...", ...}}``;
* the server pings every 20 s (the client library answers), may send
  ``serverShutdown``, and closes every connection after 24 h: reconnect.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from websockets.asyncio.client import connect

from services.exchange_service.app.binance.client import SignerUnavailableError
from services.exchange_service.app.binance.signer import LOCKED, NO_API_KEY, Signer

logger = logging.getLogger(__name__)

# Reconnect well before Binance's 24 h limit, at a time of our choosing.
MAX_CONNECTION_SECONDS = 23 * 3600
SUBSCRIBE_TIMEOUT_SECONDS = 10.0
# While the key is locked (or the signer is not up yet), check this often:
# a local socket, so no Binance connection is opened just to be refused.
SIGNER_WAIT_SECONDS = 5.0
METHOD = "userDataStream.subscribe.signature"


class UserDataStream:
    def __init__(
        self,
        *,
        ws_url: str,
        signer: Signer,
        on_event: Callable[[str], None],
        timestamp_ms: Callable[[], int],
    ) -> None:
        self._ws_url = ws_url
        self._signer = signer
        self._on_event = on_event
        self._timestamp_ms = timestamp_ms
        self._task: asyncio.Task[None] | None = None

        # CONNECTING, SUBSCRIBED, RECONNECTING, WAITING_FOR_KEY (locked signer), STOPPED
        self.state = "STOPPED"
        self.events_received = 0
        self.last_event_type: str | None = None
        self.last_event_at: datetime | None = None
        self.connected_since: datetime | None = None
        self.last_error: str | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="binance-user-data-stream")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self.state = "STOPPED"

    def status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "connected_since": self.connected_since,
            "events_received": self.events_received,
            "last_event_type": self.last_event_type,
            "last_event_at": self.last_event_at,
            "last_error": self.last_error,
        }

    async def subscribe_request(self) -> dict[str, Any]:
        params = await self._signer.sign_ws(METHOD, {"timestamp": self._timestamp_ms()})
        return {"id": str(uuid.uuid4()), "method": METHOD, "params": params}

    async def _key_ready(self) -> bool:
        """False (and the reason in last_error) while the signer cannot sign."""
        try:
            key = await self._signer.key_info()
        except SignerUnavailableError as exc:
            self.last_error = str(exc)[:300]
            return False
        if key.locked:
            self.last_error = LOCKED
            return False
        if key.fingerprint is None:
            self.last_error = NO_API_KEY
            return False
        return True

    async def _run(self) -> None:
        backoff = 1.0
        while True:
            if not await self._key_ready():
                self.state = "WAITING_FOR_KEY"
                self.connected_since = None
                await asyncio.sleep(SIGNER_WAIT_SECONDS)
                continue
            self.state = "CONNECTING" if self.connected_since is None else "RECONNECTING"
            try:
                await self._session()
                backoff = 1.0  # a clean, planned end (24 h limit, serverShutdown)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # network, protocol, refused subscription...
                self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                logger.warning(
                    "Binance user data stream lost; REST sync continues on its interval",
                    extra={"error": self.last_error, "retry_in_s": backoff},
                )
            self.connected_since = None
            self.state = "RECONNECTING"
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)

    async def _session(self) -> None:
        async with connect(self._ws_url, open_timeout=10, close_timeout=5, max_size=2**20) as ws:
            # Signed once connected, so the timestamp is fresh when Binance reads it.
            request = await self.subscribe_request()
            await ws.send(json.dumps(request))
            response = await asyncio.wait_for(
                self._await_response(ws, request["id"]), SUBSCRIBE_TIMEOUT_SECONDS
            )
            if response.get("status") != 200:
                error = response.get("error") or {}
                raise RuntimeError(
                    f"subscription refused: {error.get('code')} {error.get('msg', '')}".strip()
                )
            self.state = "SUBSCRIBED"
            self.connected_since = datetime.now(UTC)
            self.last_error = None
            logger.info("Binance user data stream subscribed")
            # Something may have happened while we were disconnected: catch up.
            self._on_event("user-stream:subscribed")

            deadline = time.monotonic() + MAX_CONNECTION_SECONDS
            while (remaining := deadline - time.monotonic()) > 0:
                try:
                    raw = await asyncio.wait_for(ws.recv(), remaining)
                except TimeoutError:
                    return
                if self._handle(raw) == "reconnect":
                    return

    async def _await_response(self, ws: Any, request_id: str) -> dict[str, Any]:
        while True:
            message = json.loads(await ws.recv())
            if isinstance(message, dict) and message.get("id") == request_id:
                return message

    def _handle(self, raw: str | bytes) -> str | None:
        try:
            message = json.loads(raw)
        except ValueError:
            return None
        event = message.get("event") if isinstance(message, dict) else None
        if not isinstance(event, dict):
            return None  # a response to a request we did not make, or noise
        event_type = str(event.get("e", "unknown"))
        self.events_received += 1
        self.last_event_type = event_type
        self.last_event_at = datetime.now(UTC)
        if event_type in ("serverShutdown", "eventStreamTerminated"):
            logger.info("Binance asked us to reconnect", extra={"event": event_type})
            return "reconnect"
        self._on_event(f"user-stream:{event_type}")
        return None
