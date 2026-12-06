"""A fake Binance Spot API: enough of it to test DFTPS end to end, offline.

It behaves like Binance where DFTPS depends on it:

* SIGNED endpoints check the ``X-MBX-APIKEY`` header, the signature over the
  exact query string, and that ``timestamp`` is within ``recvWindow`` of the
  server clock (-2015, -1022, -1021 otherwise). Two key types, as on Binance:
  HMAC-SHA256 (``FAKE_BINANCE_API_KEY`` + ``_SECRET``, hex signatures) and
  Ed25519 (base64 signatures, percent-encoded in the query). An Ed25519 key is
  "registered" with ``POST /fake/api-keys`` (its public key PEM), like
  Binance's "Register Public Key"; the API key it returns names the public key
  itself, so the fake keeps no state for it and survives restarts;
* every response carries ``X-MBX-USED-WEIGHT-1M``;
* the WebSocket API at ``/ws-api/v3`` accepts
  ``userDataStream.subscribe.signature`` and pushes ``outboundAccountPosition``
  / ``balanceUpdate`` events when the account changes;
* in ``live`` mode the ``/sapi`` wallet endpoints exist (deposits, withdrawals,
  apiRestrictions); in ``testnet`` mode they return 404, as on the Spot Testnet.

``/fake/*`` endpoints drive it (trade, deposit, withdraw, inject a 429...).

Run it standalone (the Compose override does this)::

    FAKE_BINANCE_API_KEY=... FAKE_BINANCE_API_SECRET=... \\
        uvicorn tests.support.fake_binance:app --port 9000
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import os
import time
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, unquote

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from tests.support import ed25519_ref

# An Ed25519 API key here is this prefix plus the public key in hex.
ED25519_KEY_PREFIX = "fakeEd25519"

SYMBOLS = {
    "BTCUSDT": ("BTC", "USDT"),
    "ETHUSDT": ("ETH", "USDT"),
    "BNBUSDT": ("BNB", "USDT"),
    "ETHBTC": ("ETH", "BTC"),
}
EIGHT = Decimal("0.00000001")


def _q(value: Decimal) -> str:
    return f"{value.quantize(EIGHT):f}"


class FakeBinance:
    """The account and exchange state, plus the knobs tests turn."""

    def __init__(
        self,
        *,
        api_key: str = "fake-key",
        api_secret: str = "fake-secret",
        mode: str = "testnet",
        balances: dict[str, str] | None = None,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.mode = mode
        self.balances: dict[str, list[Decimal]] = {
            asset: [Decimal(amount), Decimal(0)]
            for asset, amount in (balances or {"BTC": "1", "USDT": "10000", "BNB": "2"}).items()
        }
        self.update_time = self.now_ms()
        self.trades: list[dict[str, Any]] = []
        self.deposits: list[dict[str, Any]] = []
        self.withdrawals: list[dict[str, Any]] = []
        self.restrictions: dict[str, Any] = {
            "ipRestrict": True,
            "createTime": self.now_ms(),
            "enableReading": True,
            "enableWithdrawals": False,
            "enableInternalTransfer": False,
            "enableMargin": False,
            "enableFutures": False,
            "permitsUniversalTransfer": False,
            "enableVanillaOptions": False,
            "enableFixApiTrade": False,
            "enableFixReadOnly": True,
            "enableSpotAndMarginTrading": False,
            "enablePortfolioMarginTrading": False,
        }
        self.next_trade_id = 1000
        self.next_order_id = 5000
        self.clock_skew_ms = 0  # the server clock minus the real clock
        self.rate_limit_next = 0  # the next N requests get HTTP 429
        self.retry_after = 2
        self.weight_used = 0
        self.weight_minute = int(time.time() // 60)
        self.requests: list[str] = []  # paths, for assertions
        self.subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def now_ms(self) -> int:
        return int(time.time() * 1000) + getattr(self, "clock_skew_ms", 0)

    # -- account changes (what /fake/* calls) ---------------------------------------------------

    def _adjust(self, asset: str, delta: Decimal) -> None:
        entry = self.balances.setdefault(asset, [Decimal(0), Decimal(0)])
        entry[0] += delta

    def _touched(
        self, assets: list[str], *, delta_asset: str | None = None, delta: str = ""
    ) -> None:
        self.update_time = self.now_ms()
        event: dict[str, Any] = {
            "e": "outboundAccountPosition",
            "E": self.update_time,
            "u": self.update_time,
            "B": [
                {"a": a, "f": _q(self.balances[a][0]), "l": _q(self.balances[a][1])}
                for a in assets
                if a in self.balances
            ],
        }
        if delta_asset is not None:
            self.publish(
                {"e": "balanceUpdate", "E": self.update_time, "a": delta_asset, "d": delta}
            )
        self.publish(event)

    def publish(self, event: dict[str, Any]) -> None:
        for queue in list(self.subscribers):
            queue.put_nowait(event)

    def trade(
        self,
        symbol: str,
        side: str,
        qty: str,
        price: str,
        commission: str = "0",
        commission_asset: str | None = None,
    ) -> dict[str, Any]:
        base, quote = SYMBOLS[symbol]
        qty_d, price_d, fee = Decimal(qty), Decimal(price), Decimal(commission)
        quote_qty = (qty_d * price_d).quantize(EIGHT)
        fee_asset = commission_asset or base
        buying = side.upper() == "BUY"
        self._adjust(base, qty_d if buying else -qty_d)
        self._adjust(quote, -quote_qty if buying else quote_qty)
        if fee:
            self._adjust(fee_asset, -fee)
        self.next_trade_id += 1
        self.next_order_id += 1
        record = {
            "symbol": symbol,
            "id": self.next_trade_id,
            "orderId": self.next_order_id,
            "orderListId": -1,
            "price": _q(price_d),
            "qty": _q(qty_d),
            "quoteQty": _q(quote_qty),
            "commission": _q(fee),
            "commissionAsset": fee_asset,
            "time": self.now_ms(),
            "isBuyer": buying,
            "isMaker": False,
            "isBestMatch": True,
        }
        self.trades.append(record)
        self.publish({"e": "executionReport", "E": record["time"], "s": symbol, "X": "FILLED"})
        self._touched(sorted({base, quote, fee_asset}))
        return record

    def deposit(self, coin: str, amount: str, status: int = 1) -> dict[str, Any]:
        record = {
            "id": f"dep{len(self.deposits) + 1:06d}",
            "amount": amount,
            "coin": coin,
            "network": coin,
            "status": status,
            "address": "fake-address",
            "addressTag": "",
            "txId": f"0xfake{len(self.deposits) + 1}",
            "insertTime": self.now_ms(),
            "transferType": 0,
            "confirmTimes": "1/1",
            "unlockConfirm": 0,
            "walletType": 0,
        }
        if status in (1, 6):
            record["completeTime"] = self.now_ms()
            self._adjust(coin, Decimal(amount))
        self.deposits.append(record)
        if status in (1, 6):
            self._touched([coin], delta_asset=coin, delta=amount)
        return record

    def set_deposit_status(self, deposit_id: str, status: int) -> dict[str, Any]:
        record = next(d for d in self.deposits if d["id"] == deposit_id)
        was_credited = record["status"] in (1, 6)
        record["status"] = status
        if status in (1, 6) and not was_credited:
            record["completeTime"] = self.now_ms()
            self._adjust(record["coin"], Decimal(record["amount"]))
            self._touched([record["coin"]], delta_asset=record["coin"], delta=record["amount"])
        return record

    def withdraw(self, coin: str, amount: str, fee: str = "0", status: int = 4) -> dict[str, Any]:
        """Applying a withdrawal deducts amount + fee at once, as Binance does."""
        total = Decimal(amount) + Decimal(fee)
        self._adjust(coin, -total)
        record = {
            "id": f"wd{len(self.withdrawals) + 1:06d}",
            "amount": amount,
            "transactionFee": fee,
            "coin": coin,
            "status": status,
            "address": "fake-address",
            "txId": "",
            "applyTime": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(self.now_ms() / 1000)),
            "network": coin,
            "transferType": 0,
        }
        self.withdrawals.append(record)
        if status in (1, 3, 5):  # cancelled, rejected, failed: funds come straight back
            self._adjust(coin, total)
        self._touched([coin], delta_asset=coin, delta=f"-{total}")
        return record

    def set_withdrawal_status(self, withdrawal_id: str, status: int) -> dict[str, Any]:
        record = next(w for w in self.withdrawals if w["id"] == withdrawal_id)
        returned_before = record["status"] in (1, 3, 5)
        record["status"] = status
        if status == 6:
            record["completeTime"] = time.strftime(
                "%Y-%m-%d %H:%M:%S", time.gmtime(self.now_ms() / 1000)
            )
            record["txId"] = f"0xwd{withdrawal_id}"
        if status in (1, 3, 5) and not returned_before:
            total = Decimal(record["amount"]) + Decimal(record["transactionFee"])
            self._adjust(record["coin"], total)
            self._touched([record["coin"]], delta_asset=record["coin"], delta=str(total))
        return record

    def adjust_unmirrored(self, asset: str, delta: str) -> None:
        """A balance change DFTPS does not mirror (an Earn subscription, a Convert...)."""
        self._adjust(asset, Decimal(delta))
        self._touched([asset], delta_asset=asset, delta=delta)

    # -- request checks -----------------------------------------------------------------------

    def count_weight(self, weight: int) -> int:
        minute = int(time.time() // 60)
        if minute != self.weight_minute:
            self.weight_minute, self.weight_used = minute, 0
        self.weight_used += weight
        return self.weight_used

    @staticmethod
    def ed25519_public_key(api_key: str) -> bytes | None:
        if not api_key.startswith(ED25519_KEY_PREFIX):
            return None
        try:
            public = bytes.fromhex(api_key.removeprefix(ED25519_KEY_PREFIX))
        except ValueError:
            return None
        return public if len(public) == 32 else None

    def signature_valid(self, api_key: str, payload: str, signature: str) -> bool | None:
        """None: unknown API key. ``signature`` as sent: hex (HMAC) or base64 (Ed25519)."""
        if api_key == self.api_key:
            expected = hmac.new(
                self.api_secret.encode(), payload.encode(), hashlib.sha256
            ).hexdigest()
            return hmac.compare_digest(signature, expected)
        public = self.ed25519_public_key(api_key)
        if public is None:
            return None
        try:
            raw = base64.b64decode(signature, validate=True)
        except (binascii.Error, ValueError):
            return False
        return len(raw) == 64 and ed25519_ref.verify(public, payload.encode(), raw)

    def check_signed(self, request: Request) -> JSONResponse | None:
        api_key = request.headers.get("X-MBX-APIKEY", "")
        raw = request.url.query
        payload, _, signature = raw.rpartition("&signature=")
        # Ed25519 signatures are base64, percent-encoded in the query; hex is unchanged.
        valid = self.signature_valid(api_key, payload, unquote(signature))
        if valid is None:
            return _error(401, -2015, "Invalid API-key, IP, or permissions for action.")
        if not payload or not valid:
            return _error(400, -1022, "Signature for this request is not valid.")
        params = dict(parse_qsl(payload))
        try:
            timestamp = int(params["timestamp"])
        except (KeyError, ValueError):
            return _error(400, -1102, "Mandatory parameter 'timestamp' was not sent.")
        window = int(params.get("recvWindow", 5000))
        now = self.now_ms()
        if timestamp > now + 1000 or now - timestamp > window:
            return _error(400, -1021, "Timestamp for this request is outside of the recvWindow.")
        return None


def _error(status: int, code: int, msg: str) -> JSONResponse:
    return JSONResponse({"code": code, "msg": msg}, status_code=status)


class TradeIn(BaseModel):
    symbol: str = "BTCUSDT"
    side: str = "BUY"
    qty: str = "0.01"
    price: str = "65000"
    commission: str = "0"
    commission_asset: str | None = None


class DepositIn(BaseModel):
    coin: str = "USDT"
    amount: str = "100"
    status: int = 1


class WithdrawIn(BaseModel):
    coin: str = "USDT"
    amount: str = "50"
    fee: str = "1"
    status: int = 4


class StatusIn(BaseModel):
    status: int


class AdjustIn(BaseModel):
    asset: str
    delta: str


class PublicKeyIn(BaseModel):
    public_key_pem: str


class RateLimitIn(BaseModel):
    requests: int = 1
    retry_after: int = 2


def create_app(fake: FakeBinance | None = None) -> FastAPI:
    fake = fake or FakeBinance(
        api_key=os.environ.get("FAKE_BINANCE_API_KEY", "fake-key"),
        api_secret=os.environ.get("FAKE_BINANCE_API_SECRET", "fake-secret"),
        mode=os.environ.get("FAKE_BINANCE_MODE", "testnet"),
    )
    app = FastAPI(title="Fake Binance")
    app.state.fake = fake

    WEIGHTS = {
        "/api/v3/time": 1,
        "/api/v3/exchangeInfo": 20,
        "/api/v3/account": 20,
        "/api/v3/myTrades": 20,
    }

    @app.middleware("http")
    async def binance_behaviour(request: Request, call_next):  # type: ignore[no-untyped-def]
        path = request.url.path
        if path.startswith("/fake") or path == "/health":
            return await call_next(request)
        fake.requests.append(path)
        used = fake.count_weight(WEIGHTS.get(path, 1))
        headers = {"X-MBX-USED-WEIGHT-1M": str(used)}
        if fake.rate_limit_next > 0:
            fake.rate_limit_next -= 1
            return JSONResponse(
                {"code": -1003, "msg": "Too many requests."},
                status_code=429,
                headers={**headers, "Retry-After": str(fake.retry_after)},
            )
        if path.startswith("/sapi") and fake.mode != "live":
            return JSONResponse({"code": -1, "msg": "Not found"}, status_code=404, headers=headers)
        public = path in ("/api/v3/time", "/api/v3/exchangeInfo")
        if not public and (refused := fake.check_signed(request)) is not None:
            refused.headers.update(headers)
            return refused
        response = await call_next(request)
        response.headers.update(headers)
        return response

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "mode": fake.mode}

    @app.get("/api/v3/time")
    async def server_time() -> dict[str, int]:
        return {"serverTime": fake.now_ms()}

    @app.get("/api/v3/exchangeInfo")
    async def exchange_info(symbols: str = "[]") -> dict[str, Any]:
        wanted = json.loads(symbols) if symbols else list(SYMBOLS)
        return {
            "timezone": "UTC",
            "serverTime": fake.now_ms(),
            "symbols": [
                {
                    "symbol": symbol,
                    "status": "TRADING",
                    "baseAsset": SYMBOLS[symbol][0],
                    "quoteAsset": SYMBOLS[symbol][1],
                }
                for symbol in wanted
                if symbol in SYMBOLS
            ],
        }

    @app.get("/api/v3/account")
    async def account() -> dict[str, Any]:
        return {
            "makerCommission": 10,
            "takerCommission": 10,
            "canTrade": True,
            "canWithdraw": fake.mode == "live",
            "canDeposit": True,
            "updateTime": fake.update_time,
            "accountType": "SPOT",
            "balances": [
                {"asset": asset, "free": _q(free), "locked": _q(locked)}
                for asset, (free, locked) in sorted(fake.balances.items())
                if free or locked
            ],
            "permissions": ["SPOT"],
        }

    @app.get("/api/v3/myTrades")
    async def my_trades(symbol: str, fromId: int | None = None, limit: int = 500) -> Any:
        limit = min(limit, 1000)
        trades = [t for t in fake.trades if t["symbol"] == symbol]
        if fromId is not None:
            return [t for t in trades if t["id"] >= fromId][:limit]
        return trades[-limit:]

    @app.get("/sapi/v1/capital/deposit/hisrec")
    async def deposits(offset: int = 0, limit: int = 1000) -> Any:
        return list(reversed(fake.deposits))[offset : offset + limit]

    @app.get("/sapi/v1/capital/withdraw/history")
    async def withdrawals(offset: int = 0, limit: int = 1000) -> Any:
        return list(reversed(fake.withdrawals))[offset : offset + limit]

    @app.get("/sapi/v1/account/apiRestrictions")
    async def api_restrictions() -> dict[str, Any]:
        return fake.restrictions

    # -- WebSocket API --------------------------------------------------------------------------

    @app.websocket("/ws-api/v3")
    async def ws_api(websocket: WebSocket) -> None:
        await websocket.accept()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        pump: asyncio.Task[None] | None = None

        async def forward() -> None:
            while True:
                event = await queue.get()
                await websocket.send_text(json.dumps({"subscriptionId": 0, "event": event}))

        try:
            while True:
                request = json.loads(await websocket.receive_text())
                params = request.get("params", {})
                if request.get("method") != "userDataStream.subscribe.signature":
                    await websocket.send_text(
                        json.dumps(
                            {
                                "id": request.get("id"),
                                "status": 400,
                                "error": {"code": -1100, "msg": "Unknown method"},
                            }
                        )
                    )
                    continue
                signed = {k: v for k, v in params.items() if k != "signature"}
                payload = "&".join(f"{k}={signed[k]}" for k in sorted(signed))
                valid = fake.signature_valid(
                    str(params.get("apiKey", "")), payload, str(params.get("signature", ""))
                )
                if not valid:
                    await websocket.send_text(
                        json.dumps(
                            {
                                "id": request.get("id"),
                                "status": 401,
                                "error": {"code": -1022, "msg": "Signature not valid."},
                            }
                        )
                    )
                    continue
                fake.subscribers.add(queue)
                await websocket.send_text(
                    json.dumps(
                        {"id": request.get("id"), "status": 200, "result": {"subscriptionId": 0}}
                    )
                )
                if pump is None:
                    pump = asyncio.create_task(forward())
        except WebSocketDisconnect:
            pass
        finally:
            fake.subscribers.discard(queue)
            if pump is not None:
                pump.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pump

    # -- control ----------------------------------------------------------------------------------

    @app.post("/fake/trade")
    async def fake_trade(body: TradeIn) -> dict[str, Any]:
        return fake.trade(
            body.symbol, body.side, body.qty, body.price, body.commission, body.commission_asset
        )

    @app.post("/fake/deposit")
    async def fake_deposit(body: DepositIn) -> dict[str, Any]:
        return fake.deposit(body.coin, body.amount, body.status)

    @app.post("/fake/deposit/{deposit_id}/status")
    async def fake_deposit_status(deposit_id: str, body: StatusIn) -> dict[str, Any]:
        return fake.set_deposit_status(deposit_id, body.status)

    @app.post("/fake/withdraw")
    async def fake_withdraw(body: WithdrawIn) -> dict[str, Any]:
        return fake.withdraw(body.coin, body.amount, body.fee, body.status)

    @app.post("/fake/withdraw/{withdrawal_id}/status")
    async def fake_withdraw_status(withdrawal_id: str, body: StatusIn) -> dict[str, Any]:
        return fake.set_withdrawal_status(withdrawal_id, body.status)

    @app.post("/fake/adjust")
    async def fake_adjust(body: AdjustIn) -> dict[str, str]:
        fake.adjust_unmirrored(body.asset, body.delta)
        return {"status": "adjusted"}

    @app.post("/fake/api-keys")
    async def fake_register_public_key(body: PublicKeyIn) -> Any:
        """Binance's "Register Public Key": the API key for an Ed25519 public key."""
        try:
            public = ed25519_ref.public_key_from_pem(body.public_key_pem)
        except ValueError as exc:
            return _error(400, -1102, f"Not an Ed25519 public key: {exc}")
        return {"api_key": ED25519_KEY_PREFIX + public.hex(), "key_type": "ed25519"}

    @app.post("/fake/rate-limit")
    async def fake_rate_limit(body: RateLimitIn) -> dict[str, int]:
        fake.rate_limit_next, fake.retry_after = body.requests, body.retry_after
        return {"rate_limit_next": fake.rate_limit_next}

    @app.post("/fake/permissions")
    async def fake_permissions(body: dict[str, Any]) -> dict[str, Any]:
        fake.restrictions.update(body)
        return fake.restrictions

    @app.get("/fake/state")
    async def fake_state() -> dict[str, Any]:
        return {
            "mode": fake.mode,
            "balances": {a: [_q(f), _q(lk)] for a, (f, lk) in sorted(fake.balances.items())},
            "trades": len(fake.trades),
            "deposits": len(fake.deposits),
            "withdrawals": len(fake.withdrawals),
            "subscribers": len(fake.subscribers),
        }

    return app


app = create_app()
