"""The read-only Binance client, against the fake Binance (in process, no network)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
from decimal import Decimal

import httpx
import pytest
import uvicorn

from services.exchange_service.app.binance.client import (
    BinanceAPIError,
    BinanceAuthError,
    BinanceClient,
    BinanceRateLimitError,
    key_fingerprint,
    sign,
)
from services.exchange_service.app.binance.models import (
    ApiRestrictions,
    Deposit,
    DepositStatus,
    Withdrawal,
    WithdrawalStatus,
)
from services.exchange_service.app.binance.signer import HmacSigner, Signer
from services.exchange_service.app.binance.user_stream import UserDataStream
from tests.support.fake_binance import FakeBinance, create_app

KEY, SECRET = "test-key", "test-secret"


def make(fake: FakeBinance, *, secret: str = SECRET, signer: Signer | None = None) -> BinanceClient:
    http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(fake)), base_url="http://binance.test"
    )
    return BinanceClient(
        signer=signer or HmacSigner(KEY, secret), rest_url="http://binance.test", http=http
    )


@pytest.fixture
def fake() -> FakeBinance:
    return FakeBinance(api_key=KEY, api_secret=SECRET, mode="testnet")


def test_the_signature_matches_binances_documented_example():
    # From Binance's API docs ("SIGNED endpoint examples for POST /api/v3/order").
    secret = "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j"
    query = (
        "symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1"
        "&recvWindow=5000&timestamp=1499827319559"
    )
    assert sign(secret, query) == "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"


def test_a_fingerprint_names_a_key_without_revealing_it():
    assert key_fingerprint(KEY) == key_fingerprint(KEY)
    assert key_fingerprint(KEY) != key_fingerprint("other")
    assert KEY not in key_fingerprint(KEY) and len(key_fingerprint(KEY)) == 16


async def test_the_account_is_read_with_exact_decimals(fake):
    client = make(fake)
    await client.sync_time()
    snapshot = await client.account()
    balances = {b.asset: b for b in snapshot.balances}
    assert balances["BTC"].free == Decimal("1")
    assert balances["USDT"].total == Decimal("10000")
    assert client.used_weight_1m is not None


async def test_trades_page_from_an_id(fake):
    client = make(fake)
    first = fake.trade("BTCUSDT", "BUY", "0.01", "65000", "0.00001")
    fake.trade("BTCUSDT", "SELL", "0.005", "66000")
    trades = await client.my_trades("BTCUSDT", from_id=first["id"] + 1)
    assert [t.id for t in trades] == [first["id"] + 1]
    assert trades[0].quote_qty == Decimal("330") and not trades[0].is_buyer
    newest = await client.my_trades("BTCUSDT")
    assert [t.id for t in newest] == [first["id"], first["id"] + 1]


async def test_a_wrong_secret_is_an_auth_error_not_a_retry(fake):
    client = make(fake, secret="wrong")
    with pytest.raises(BinanceAuthError) as caught:
        await client.account()
    assert caught.value.code == -1022
    assert "wrong" not in str(caught.value)  # the secret never appears in an error


async def test_a_429_is_reported_with_its_retry_after_and_never_retried(fake):
    client = make(fake)
    fake.rate_limit_next, fake.retry_after = 1, 7
    with pytest.raises(BinanceRateLimitError) as caught:
        await client.account()
    assert caught.value.retry_after == 7 and not caught.value.banned
    assert fake.requests == ["/api/v3/account"]  # one request: the client did not hammer it


async def test_a_drifted_clock_is_measured_again_once(fake):
    client = make(fake)
    fake.clock_skew_ms = 120_000  # Binance's clock is two minutes ahead of ours
    snapshot = await client.account()  # -1021, resync, retry
    assert snapshot.balances
    assert abs(client.clock_offset_ms - 120_000) < 2_000
    assert fake.requests.count("/api/v3/time") == 1


async def test_wallet_endpoints_do_not_exist_on_the_testnet(fake):
    client = make(fake)
    with pytest.raises(BinanceAPIError) as caught:
        await client.api_restrictions()
    assert caught.value.status == 404


async def test_live_wallet_history_parses_binance_formats():
    fake = FakeBinance(api_key=KEY, api_secret=SECRET, mode="live")
    client = make(fake)
    fake.deposit("USDT", "100.5", status=6)
    fake.withdraw("BTC", "0.1", fee="0.0002", status=4)
    restrictions = await client.api_restrictions()
    assert restrictions.unsafe_permissions() == []
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    [deposit] = await client.deposit_history(start=now - timedelta(days=1), end=now)
    [withdrawal] = await client.withdraw_history(start=now - timedelta(days=1), end=now)
    assert deposit.normalized_status is DepositStatus.CREDITED
    assert deposit.amount == Decimal("100.5") and deposit.complete_time is not None
    assert withdrawal.normalized_status is WithdrawalStatus.PENDING
    assert withdrawal.apply_time.tzinfo is not None and withdrawal.complete_time is None


def test_any_permission_beyond_reading_makes_a_key_unsafe():
    key = ApiRestrictions.model_validate(
        {"enableReading": True, "enableWithdrawals": True, "enableSpotAndMarginTrading": True}
    )
    assert key.unsafe_permissions() == ["withdrawals", "spot & margin trading"]
    assert ApiRestrictions.model_validate({"enableReading": True}).unsafe_permissions() == []


@pytest.mark.parametrize(
    ("code", "status"),
    [(0, DepositStatus.PENDING), (6, DepositStatus.CREDITED), (1, DepositStatus.CREDITED),
     (7, DepositStatus.REJECTED), (99, DepositStatus.UNKNOWN)],
)  # fmt: skip
def test_deposit_statuses_are_normalized(code, status):
    deposit = Deposit.model_validate(
        {"id": "1", "coin": "BTC", "amount": "1", "status": code, "insertTime": 1_700_000_000_000}
    )
    assert deposit.normalized_status is status


def test_withdrawal_text_times_are_utc_and_empty_completion_is_none():
    withdrawal = Withdrawal.model_validate(
        {
            "id": "w1",
            "coin": "USDT",
            "amount": "8.91",
            "transactionFee": "0.004",
            "status": 6,
            "applyTime": "2019-10-12 11:12:02",
            "completeTime": "",
        }
    )
    assert withdrawal.apply_time.isoformat() == "2019-10-12T11:12:02+00:00"
    assert withdrawal.complete_time is None
    assert withdrawal.normalized_status is WithdrawalStatus.COMPLETED


# -- user data stream (a real WebSocket against the fake, on a local port) ---------------------


@contextlib.asynccontextmanager
async def serve(fake: FakeBinance):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_app(fake), host="127.0.0.1", port=port, log_level="warning")
    )
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn exposes a flag, not an event
        await asyncio.sleep(0.02)
    try:
        yield f"ws://127.0.0.1:{port}/ws-api/v3"
    finally:
        server.should_exit = True
        await task


async def wait_for(condition, seconds: float = 5.0) -> None:
    async with asyncio.timeout(seconds):
        while not condition():  # noqa: ASYNC110 - polls state another task changes
            await asyncio.sleep(0.02)


async def test_the_user_stream_rings_the_doorbell_on_account_changes(fake):
    rings: list[str] = []
    async with serve(fake) as ws_url:
        stream = UserDataStream(
            ws_url=ws_url,
            signer=HmacSigner(KEY, SECRET),
            on_event=rings.append,
            timestamp_ms=fake.now_ms,
        )
        stream.start()
        try:
            await wait_for(lambda: stream.state == "SUBSCRIBED")
            assert rings == ["user-stream:subscribed"]  # catch up after (re)connecting
            fake.trade("BTCUSDT", "BUY", "0.01", "65000")
            await wait_for(lambda: "user-stream:outboundAccountPosition" in rings)
            assert "user-stream:executionReport" in rings
        finally:
            await stream.stop()


async def test_a_refused_subscription_is_retried_not_fatal(fake):
    async with serve(fake) as ws_url:
        stream = UserDataStream(
            ws_url=ws_url,
            signer=HmacSigner(KEY, "wrong"),
            on_event=lambda _: None,
            timestamp_ms=fake.now_ms,
        )
        stream.start()
        try:
            await wait_for(lambda: stream.last_error is not None)
            assert "subscription refused" in stream.last_error
            assert stream.state in ("RECONNECTING", "CONNECTING")
        finally:
            await stream.stop()


async def test_the_subscribe_request_is_signed_over_sorted_parameters():
    stream = UserDataStream(
        ws_url="ws://unused",
        signer=HmacSigner(KEY, SECRET),
        on_event=lambda _: None,
        timestamp_ms=lambda: 1_747_385_641_636,
    )
    request = await stream.subscribe_request()
    params = request["params"]
    assert request["method"] == "userDataStream.subscribe.signature"
    assert params["signature"] == sign(SECRET, f"apiKey={KEY}&timestamp=1747385641636")
    json.dumps(request)  # serializable as sent
