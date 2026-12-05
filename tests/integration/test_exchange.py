"""Binance -> exchange-service -> ledger, end to end, against the fake Binance.

Needs the stack started with the fake Binance override (CI does this)::

    make up-fake-binance

Skipped when the exchange-service is not configured or the fake is not
reachable: these tests drive the fake's /fake/* knobs, which a real Binance
account does not have.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest

FAKE_BINANCE_URL = os.environ.get("FAKE_BINANCE_URL", "http://localhost:9000")


@pytest.fixture(scope="module")
def fake() -> httpx.Client:
    client = httpx.Client(base_url=FAKE_BINANCE_URL, timeout=10.0, trust_env=False)
    try:
        client.get("/health").raise_for_status()
    except httpx.HTTPError:
        pytest.skip(f"no fake Binance at {FAKE_BINANCE_URL}; run `make up-fake-binance`")
    yield client
    client.close()


@pytest.fixture(scope="module")
def mirrored(gateway: httpx.Client, fake: httpx.Client) -> dict[str, Any]:
    """Wait until the current connection's opening is posted and reconciled."""
    status = gateway.get("/v1/exchange/status").json()
    if not status["configured"] or status["rest_url"] != "http://fake-binance:9000":
        pytest.skip("exchange-service is not running against the fake Binance")
    return wait_for(
        gateway,
        lambda s: (s["reconciliation"] or {}).get("status") == "MATCHED",
        "the opening balance to reconcile",
    )


def wait_for(
    gateway: httpx.Client, condition: Callable[[dict[str, Any]], bool], what: str, seconds=45.0
) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while True:
        status = gateway.get("/v1/exchange/status").json()
        if status["connection"] and condition(status):
            return status
        if time.monotonic() > deadline:
            pytest.fail(f"timed out waiting for {what}: {status}")
        time.sleep(0.5)


def lines(status: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {line["asset"]: line for line in status["reconciliation"]["lines"]}


def test_the_opening_balance_is_in_the_ledger(gateway: httpx.Client, mirrored: dict[str, Any]):
    assert mirrored["connection"]["opening_status"] in {"POSTED", "EMPTY"}
    balances = gateway.get("/v1/exchange/balances").json()
    assert balances, "the fake Binance account holds BTC, USDT and BNB"
    for balance in balances:
        assert balance["reconciliation"]["status"] == "MATCHED", balance
        ledger = gateway.get(f"/v1/balances/{balance['ledger_account_id']}").json()
        assert ledger["kind"] == "EXTERNAL"
        assert ledger["currency"] == balance["asset"]
        assert ledger["balance"] == balance["total_minor"]


def test_a_trade_is_posted_to_the_ledger_and_reconciles(
    gateway: httpx.Client, fake: httpx.Client, mirrored: dict[str, Any]
):
    before = lines(mirrored)
    trade = fake.post(
        "/fake/trade",
        json={
            "symbol": "ETHUSDT",
            "side": "BUY",
            "qty": "0.5",
            "price": "3000",
            "commission": "0.0005",
            "commission_asset": "ETH",
        },
    ).json()

    def posted(status: dict[str, Any]) -> bool:
        trades = gateway.get("/v1/exchange/trades", params={"symbol": "ETHUSDT"}).json()["items"]
        mine = [t for t in trades if t["trade_id"] == trade["id"]]
        if not mine or mine[0]["ledger_status"] != "POSTED":
            return False
        if (status["reconciliation"] or {}).get("status") != "MATCHED":
            return False
        # The latest reconciliation must have seen the trade: a run whose snapshot
        # predates it is still MATCHED (the trade is newer than the snapshot).
        now = lines(status)
        return (
            "ETH" in now
            and now["ETH"]["binance"] != before.get("ETH", {}).get("binance", 0)
            and now["ETH"]["queued"] == 0
            and now["USDT"]["queued"] == 0
        )

    status = wait_for(gateway, posted, "the trade to be posted and reconciled")
    after = lines(status)
    assert after["ETH"]["ledger"] - before.get("ETH", {}).get("ledger", 0) == 49_950_000
    assert after["USDT"]["ledger"] - before["USDT"]["ledger"] == -150_000_000_000
    assert all(line["difference"] == 0 for line in after.values())

    reference = (
        f"binance:{status['connection']['id'].replace('-', '')}:trade:ETHUSDT:{trade['id']}:B"
    )
    transactions = gateway.get(
        "/v1/ledger/transactions",
        params={"kind": ["EXCHANGE_TRADE", "EXCHANGE_FEE"], "limit": 50},
    ).json()["items"]
    legs = [t for t in transactions if t["reference"].startswith(f"{reference}:")]
    assert sorted((t["kind"], t["currency"], t["amount"]) for t in legs) == [
        ("EXCHANGE_FEE", "ETH", 50_000),
        ("EXCHANGE_TRADE", "ETH", 50_000_000),
        ("EXCHANGE_TRADE", "USDT", 150_000_000_000),
    ]
    assert gateway.get("/v1/ledger/trial-balance").json()["balanced"] is True


def test_a_change_the_mirror_cannot_see_is_a_mismatch_until_rebaselined(
    gateway: httpx.Client, fake: httpx.Client, mirrored: dict[str, Any]
):
    # Something DFTPS does not mirror (Earn, Convert, dust...) changes the balance.
    fake.post("/fake/adjust", json={"asset": "BNB", "delta": "-0.25"}).raise_for_status()
    gateway.post("/v1/exchange/sync").raise_for_status()
    status = wait_for(
        gateway,
        lambda s: (s["reconciliation"] or {}).get("status") == "MISMATCH",
        "the difference to be confirmed as a mismatch",
    )
    assert status["reconciliation"]["mismatched_assets"] == ["BNB"]
    assert lines(status)["BNB"]["difference"] == -25_000_000  # reported, never absorbed

    assert gateway.post("/v1/exchange/rebaseline").status_code == 422  # confirm is required
    retired = status["connection"]["id"]
    gateway.post("/v1/exchange/rebaseline", params={"confirm": "true"}).raise_for_status()
    status = wait_for(
        gateway,
        lambda s: (
            s["connection"]["id"] != retired
            and (s["reconciliation"] or {}).get("status") == "MATCHED"
        ),
        "a new opening balance to reconcile",
    )
    assert status["connection"]["status"] == "ACTIVE"
