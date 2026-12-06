"""A read-only Binance Spot REST client.

Only GET endpoints exist here. DFTPS never places an order, moves funds or
withdraws: there is no code that could, whatever key it is given.

Signed requests (Binance "SIGNED" endpoints):

* the query string carries ``timestamp`` (Binance's clock, in ms) and
  ``recvWindow``; Binance refuses requests older than the window;
* ``signature`` over the exact query string is appended last. A *signer*
  (signer.py) makes it: dftps-signer, which holds the key outside this
  process (Ed25519 or HMAC), or the HMAC secret from ``.env``;
* the API key travels in the ``X-MBX-APIKEY`` header.

No key material is logged or stored here. Errors are typed, so the caller can
tell "slow down" from "fix the key" from "unlock the key".
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx
from pydantic import TypeAdapter, ValidationError

from services.exchange_service.app.binance.models import (
    AccountSnapshot,
    ApiRestrictions,
    Deposit,
    SymbolInfo,
    Trade,
    Withdrawal,
    to_epoch_ms,
)

if TYPE_CHECKING:
    from services.exchange_service.app.binance.signer import KeyInfo, Signer

logger = logging.getLogger(__name__)

# Binance's own limits: a request's weight is counted per IP per minute.
REQUEST_WEIGHT_LIMIT_PER_MINUTE = 6000
# Above this share of the limit, the client waits for the next minute instead
# of risking a 429 (and, if ignored, an IP ban: HTTP 418).
WEIGHT_SAFETY_RATIO = 0.8
MAX_PAGE = 1000

_TRADES = TypeAdapter(list[Trade])
_DEPOSITS = TypeAdapter(list[Deposit])
_WITHDRAWALS = TypeAdapter(list[Withdrawal])

# Binance error codes that mean "the credentials are wrong", not "try again".
_AUTH_CODES = frozenset({-1002, -1022, -2008, -2014, -2015})
_TIMESTAMP_OUTSIDE_WINDOW = -1021


class BinanceError(Exception):
    """Anything that stopped a Binance call."""


class BinanceUnavailableError(BinanceError):
    """Network error, timeout or 5xx: Binance's state is unknown; try later."""


class BinanceRateLimitError(BinanceError):
    """429 (slow down) or 418 (IP banned for ignoring 429s): wait ``retry_after`` seconds."""

    def __init__(self, message: str, *, retry_after: float, banned: bool) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.banned = banned


class BinanceAPIError(BinanceError):
    """Binance refused the request: ``{"code": -1121, "msg": "Invalid symbol."}``."""

    def __init__(self, status: int, code: int | None, message: str) -> None:
        super().__init__(f"HTTP {status}, code {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class BinanceAuthError(BinanceAPIError):
    """The key, its secret, its IP allow-list or its permissions are wrong."""


class SignerError(BinanceError):
    """The signer (signer.py) could not sign: nothing was sent to Binance."""


class SignerLockedError(SignerError):
    """The key is sealed and the owner has not unlocked it since the signer started."""


class SignerUnavailableError(SignerError):
    """No signer to ask (not running, socket not reachable), or it holds no usable key yet."""


class SignerRefusedError(SignerError):
    """The signer refused the request (not one of DFTPS's read-only requests, bad input)."""


def sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def key_fingerprint(api_key: str) -> str:
    """A stable, non-secret name for a key: enough to tell keys apart, useless to an attacker."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:16]


class BinanceClient:
    def __init__(
        self,
        *,
        signer: Signer,
        rest_url: str,
        recv_window_ms: int = 5000,
        http: httpx.AsyncClient | None = None,
        timeout_s: float = 10.0,
        max_attempts: int = 3,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.signer = signer
        self._recv_window_ms = recv_window_ms
        self._max_attempts = max_attempts
        self._clock = clock
        self._owns_http = http is None
        self._http = http or httpx.AsyncClient(
            base_url=rest_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s, connect=5.0),
            headers={"User-Agent": "dfps-exchange-service"},
        )
        # Binance's clock minus ours, in ms. Signed requests use Binance's clock.
        self.clock_offset_ms = 0
        self.clock_synced_at: float | None = None
        # From the X-MBX-USED-WEIGHT-1M header of the latest response.
        self.used_weight_1m: int | None = None
        # The key as the signer last described it (refresh_key), and its API
        # key's fingerprint: what identifies the mirrored connection.
        self.key: KeyInfo | None = None
        self.fingerprint: str | None = None

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def refresh_key(self) -> KeyInfo:
        """Ask the signer which key it holds (it may have been replaced or locked)."""
        self.key = await self.signer.key_info()
        self.fingerprint = self.key.fingerprint
        return self.key

    # -- clock ----------------------------------------------------------------------------

    async def sync_time(self) -> int:
        """Measure Binance's clock against ours (half the round trip as latency)."""
        before = self._clock()
        payload = await self._request("/api/v3/time")
        after = self._clock()
        midpoint_ms = int((before + after) / 2 * 1000)
        self.clock_offset_ms = int(payload["serverTime"]) - midpoint_ms
        self.clock_synced_at = after
        return self.clock_offset_ms

    def timestamp_ms(self) -> int:
        return int(self._clock() * 1000) + self.clock_offset_ms

    # -- endpoints --------------------------------------------------------------------------

    async def exchange_info(self, symbols: Sequence[str]) -> dict[str, SymbolInfo]:
        if not symbols:
            return {}
        listed = "[" + ",".join(f'"{symbol}"' for symbol in symbols) + "]"
        payload = await self._request("/api/v3/exchangeInfo", {"symbols": listed})
        infos = [SymbolInfo.model_validate(item) for item in payload.get("symbols", [])]
        return {info.symbol: info for info in infos}

    async def account(self) -> AccountSnapshot:
        payload = await self._request("/api/v3/account", {"omitZeroBalances": "true"}, signed=True)
        return AccountSnapshot.model_validate(payload)

    async def my_trades(
        self, symbol: str, *, from_id: int | None = None, limit: int = MAX_PAGE
    ) -> list[Trade]:
        """Trades with id >= ``from_id`` (oldest first); without it, the newest ``limit``."""
        params: dict[str, Any] = {"symbol": symbol, "limit": min(limit, MAX_PAGE)}
        if from_id is not None:
            params["fromId"] = from_id
        return _TRADES.validate_python(await self._request("/api/v3/myTrades", params, signed=True))

    async def deposit_history(
        self, *, start: datetime, end: datetime, offset: int = 0, limit: int = MAX_PAGE
    ) -> list[Deposit]:
        params = {
            "startTime": to_epoch_ms(start),
            "endTime": to_epoch_ms(end),
            "offset": offset,
            "limit": min(limit, MAX_PAGE),
        }
        return _DEPOSITS.validate_python(
            await self._request("/sapi/v1/capital/deposit/hisrec", params, signed=True)
        )

    async def withdraw_history(
        self, *, start: datetime, end: datetime, offset: int = 0, limit: int = MAX_PAGE
    ) -> list[Withdrawal]:
        params = {
            "startTime": to_epoch_ms(start),
            "endTime": to_epoch_ms(end),
            "offset": offset,
            "limit": min(limit, MAX_PAGE),
        }
        return _WITHDRAWALS.validate_python(
            await self._request("/sapi/v1/capital/withdraw/history", params, signed=True)
        )

    async def api_restrictions(self) -> ApiRestrictions:
        payload = await self._request("/sapi/v1/account/apiRestrictions", {}, signed=True)
        return ApiRestrictions.model_validate(payload)

    # -- transport ----------------------------------------------------------------------------

    async def _signed_query(self, path: str, params: Mapping[str, Any]) -> tuple[str, str]:
        pairs = [(name, str(value)) for name, value in params.items()]
        pairs += [
            ("recvWindow", str(self._recv_window_ms)),
            ("timestamp", str(self.timestamp_ms())),
        ]
        query, api_key = await self.signer.sign_query(path, pairs)
        if self.fingerprint is not None and key_fingerprint(api_key) != self.fingerprint:
            # Replaced between two requests of one sync: never mix two keys' data.
            raise SignerError("The signer's key changed during this sync; the next one uses it.")
        return query, api_key

    async def _request(
        self, path: str, params: Mapping[str, Any] | None = None, *, signed: bool = False
    ) -> Any:
        params = dict(params or {})
        resynced = False
        attempt = 0
        while True:
            attempt += 1
            await self._respect_weight_budget()
            # The exact signed string is sent as-is, so what Binance verifies is
            # byte-for-byte what was signed.
            headers: dict[str, str] = {}
            if signed:
                query, api_key = await self._signed_query(path, params)
                headers["X-MBX-APIKEY"] = api_key
            else:
                query = urlencode(params)
            url = f"{path}?{query}" if query else path
            try:
                response = await self._http.get(url, headers=headers)
            except httpx.HTTPError as exc:
                if attempt < self._max_attempts:
                    await asyncio.sleep(0.5 * 2**attempt)
                    continue
                raise BinanceUnavailableError(f"GET {path}: {type(exc).__name__}: {exc}") from exc

            self._record_weight(response)
            if response.status_code in (418, 429):
                retry_after = _retry_after(response)
                raise BinanceRateLimitError(
                    f"GET {path}: HTTP {response.status_code}; retry after {retry_after:g}s",
                    retry_after=retry_after,
                    banned=response.status_code == 418,
                )
            if response.status_code >= 500:
                # Unknown state, but these are reads: retrying is safe.
                if attempt < self._max_attempts:
                    await asyncio.sleep(0.5 * 2**attempt)
                    continue
                raise BinanceUnavailableError(f"GET {path}: HTTP {response.status_code}")
            if response.status_code >= 400:
                code, message = _error_body(response)
                if code == _TIMESTAMP_OUTSIDE_WINDOW and signed and not resynced:
                    await self.sync_time()  # our clock drifted: measure again, once
                    resynced = True
                    continue
                error_type = (
                    BinanceAuthError
                    if response.status_code == 401 or code in _AUTH_CODES
                    else BinanceAPIError
                )
                raise error_type(response.status_code, code, message)
            try:
                return response.json()
            except ValueError as exc:
                raise BinanceUnavailableError(f"GET {path}: response is not JSON") from exc

    def _record_weight(self, response: httpx.Response) -> None:
        used = response.headers.get("X-MBX-USED-WEIGHT-1M")
        if used is not None and used.isdigit():
            self.used_weight_1m = int(used)

    async def _respect_weight_budget(self) -> None:
        if self.used_weight_1m is None:
            return
        if self.used_weight_1m < REQUEST_WEIGHT_LIMIT_PER_MINUTE * WEIGHT_SAFETY_RATIO:
            return
        # Weight resets at the start of each minute (Binance's clock).
        wait_s = 60 - (self.timestamp_ms() / 1000) % 60 + 0.5
        logger.warning(
            "Binance request weight nearly spent; waiting for the next minute",
            extra={"used_weight_1m": self.used_weight_1m, "wait_s": round(wait_s, 1)},
        )
        await asyncio.sleep(wait_s)
        self.used_weight_1m = None


def _retry_after(response: httpx.Response) -> float:
    header = response.headers.get("Retry-After", "")
    try:
        return max(float(header), 1.0)
    except ValueError:
        return 60.0


def _error_body(response: httpx.Response) -> tuple[int | None, str]:
    try:
        body = response.json()
    except ValueError:
        return None, response.text[:200]
    if isinstance(body, dict):
        code = body.get("code")
        return (code if isinstance(code, int) else None), str(body.get("msg", ""))[:300]
    return None, str(body)[:200]


def describe(exc: BaseException) -> str:
    """A one-line reason for the dashboard; never includes a key or a signature."""
    if isinstance(exc, ValidationError):
        return f"unexpected Binance response: {exc.error_count()} field error(s)"
    return str(exc)[:300]
