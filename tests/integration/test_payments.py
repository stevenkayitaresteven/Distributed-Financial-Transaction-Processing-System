"""Payments end to end via the gateway: intake -> outbox -> ledger -> payment -> notification."""

from __future__ import annotations

import asyncio
import time
import uuid

import httpx

from scripts.owner_token import auth_headers
from tests.integration.conftest import GATEWAY_URL

# -- helpers ---------------------------------------------------------------------------


def open_account(gateway: httpx.Client, currency: str = "KRW") -> str:
    response = gateway.post(
        "/v1/accounts", json={"owner_name": f"it-{uuid.uuid4().hex[:6]}", "currency": currency}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def wait_until_decided(gateway: httpx.Client, payment_id: str, within_s: float = 10.0) -> dict:
    deadline = time.monotonic() + within_s
    while True:
        payment = gateway.get(f"/v1/payments/{payment_id}").json()
        if payment["status"] != "PENDING" or time.monotonic() > deadline:
            return payment
        time.sleep(0.05)


def deposit(gateway: httpx.Client, account_id: str, amount: int, currency: str = "KRW") -> dict:
    response = gateway.post(
        "/v1/deposits",
        json={"account_id": account_id, "amount": amount, "currency": currency},
        headers=key(),
    )
    assert response.status_code == 202, response.text
    payment = wait_until_decided(gateway, response.json()["id"])
    assert payment["status"] == "COMPLETED", payment
    return payment


def transfer_body(source: str, destination: str, amount: int, currency: str = "KRW") -> dict:
    return {
        "source_account_id": source,
        "destination_account_id": destination,
        "amount": amount,
        "currency": currency,
    }


def balance(gateway: httpx.Client, account_id: str) -> int:
    response = gateway.get(f"/v1/balances/{account_id}")
    assert response.status_code == 200, response.text
    return response.json()["balance"]


def notifications(gateway: httpx.Client, payment_id: str, expected: int) -> list[dict]:
    deadline = time.monotonic() + 10
    items: list[dict] = []
    while time.monotonic() < deadline:
        items = gateway.get("/v1/notifications", params={"payment_id": payment_id}).json()["items"]
        if len(items) >= expected:
            break
        time.sleep(0.05)
    return items


# -- the brief's example --------------------------------------------------------------


def test_transfer_from_a_to_b_moves_exactly_100000_won(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 1_000_000)
    deposit(gateway, b, 200_000)

    response = gateway.post("/v1/transfers", json=transfer_body(a, b, 100_000), headers=key())
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "PENDING"
    assert response.headers["location"] == f"/v1/payments/{response.json()['id']}"

    payment = wait_until_decided(gateway, response.json()["id"])
    assert payment["status"] == "COMPLETED", payment
    assert [(h["from_status"], h["to_status"]) for h in payment["history"]] == [
        (None, "PENDING"),
        ("PENDING", "COMPLETED"),
    ]
    assert balance(gateway, a) == 900_000
    assert balance(gateway, b) == 300_000

    # Both sides were recorded, in one balanced ledger transaction.
    ledger = gateway.get(f"/v1/ledger/transactions/{payment['ledger_transaction_id']}").json()
    assert ledger["status"] == "POSTED" and ledger["payment_id"] == payment["id"]
    lines = {
        (p["account_id"], p["direction"], p["amount"], p["balance_after"])
        for p in ledger["postings"]
    }
    assert lines == {(a, "DEBIT", 100_000, 900_000), (b, "CREDIT", 100_000, 300_000)}

    # Both parties were notified.
    sent_and_received = {
        (n["account_id"], n["kind"]) for n in notifications(gateway, payment["id"], 2)
    }
    assert sent_and_received == {(a, "PAYMENT_SENT"), (b, "PAYMENT_RECEIVED")}


def test_statement_lists_an_accounts_postings_newest_first(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 1_000)
    response = gateway.post("/v1/transfers", json=transfer_body(a, b, 300), headers=key())
    wait_until_decided(gateway, response.json()["id"])

    statement = gateway.get(f"/v1/ledger/accounts/{a}/postings").json()
    assert [
        (line["kind"], line["direction"], line["balance_after"]) for line in statement["items"]
    ] == [
        ("TRANSFER", "DEBIT", 700),
        ("DEPOSIT", "CREDIT", 1_000),
    ]


# -- authorization: declines move no money --------------------------------------------


def test_insufficient_funds_is_declined_by_the_ledger(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 50_000)

    response = gateway.post("/v1/transfers", json=transfer_body(a, b, 100_000), headers=key())
    payment = wait_until_decided(gateway, response.json()["id"])

    assert payment["status"] == "DECLINED"
    assert payment["decline_reason"] == "INSUFFICIENT_FUNDS"
    assert balance(gateway, a) == 50_000
    assert balance(gateway, b) == 0
    ledger = gateway.get(f"/v1/ledger/transactions/{payment['ledger_transaction_id']}").json()
    assert ledger["status"] == "REJECTED" and ledger["postings"] == []
    [notice] = notifications(gateway, payment["id"], 1)
    assert notice["account_id"] == a and notice["kind"] == "PAYMENT_DECLINED"


def test_currency_mismatch_is_declined_at_intake(gateway):
    won, dollars = open_account(gateway, "KRW"), open_account(gateway, "USD")
    deposit(gateway, won, 10_000)

    response = gateway.post("/v1/transfers", json=transfer_body(won, dollars, 1_000), headers=key())

    assert response.status_code == 201  # decided immediately, nothing for the ledger to do
    assert response.json()["status"] == "DECLINED"
    assert response.json()["decline_reason"] == "CURRENCY_MISMATCH"
    assert balance(gateway, won) == 10_000


def test_a_frozen_account_can_neither_send_nor_receive(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 10_000)
    assert gateway.patch(f"/v1/accounts/{a}", json={"status": "FROZEN"}).status_code == 200

    sending = gateway.post("/v1/transfers", json=transfer_body(a, b, 1_000), headers=key())
    receiving = gateway.post("/v1/transfers", json=transfer_body(b, a, 1_000), headers=key())
    for response in (sending, receiving):
        assert response.status_code == 201
        assert response.json()["decline_reason"] == "ACCOUNT_NOT_ACTIVE"

    assert gateway.patch(f"/v1/accounts/{a}", json={"status": "ACTIVE"}).status_code == 200
    unfrozen = gateway.post("/v1/transfers", json=transfer_body(a, b, 1_000), headers=key())
    assert wait_until_decided(gateway, unfrozen.json()["id"])["status"] == "COMPLETED"


def test_unknown_accounts_are_rejected_without_creating_a_payment(gateway):
    a = open_account(gateway)
    response = gateway.post(
        "/v1/transfers", json=transfer_body(a, str(uuid.uuid4()), 1), headers=key()
    )
    assert response.status_code == 422
    assert "destination_account_id" in response.json()["detail"]


# -- idempotency ---------------------------------------------------------------------


def test_a_retried_request_returns_the_same_payment_and_moves_money_once(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 1_000_000)
    headers, body = key(), transfer_body(a, b, 100_000)

    first = gateway.post("/v1/transfers", json=body, headers=headers)
    wait_until_decided(gateway, first.json()["id"])
    retry = gateway.post("/v1/transfers", json=body, headers=headers)

    assert first.status_code == 202
    assert retry.status_code == 200
    assert retry.headers["idempotent-replayed"] == "true"
    assert retry.json()["id"] == first.json()["id"]
    assert retry.json()["status"] == "COMPLETED"
    assert balance(gateway, a) == 900_000


def test_concurrent_retries_with_one_key_create_one_payment(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 1_000_000)
    headers, body = key(), transfer_body(a, b, 100_000)

    async def burst() -> list[httpx.Response]:
        async with httpx.AsyncClient(
            base_url=GATEWAY_URL, headers=auth_headers(), trust_env=False, timeout=10
        ) as client:
            return await asyncio.gather(
                *(client.post("/v1/transfers", json=body, headers=headers) for _ in range(8))
            )

    responses = asyncio.run(burst())
    assert {r.json()["id"] for r in responses} == {responses[0].json()["id"]}
    assert sorted(r.status_code for r in responses) == [200] * 7 + [202]
    wait_until_decided(gateway, responses[0].json()["id"])
    assert balance(gateway, a) == 900_000


def test_reusing_a_key_for_a_different_request_is_refused(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 10_000)
    headers = key()
    assert (
        gateway.post("/v1/transfers", json=transfer_body(a, b, 100), headers=headers).status_code
        == 202
    )

    response = gateway.post("/v1/transfers", json=transfer_body(a, b, 999), headers=headers)

    assert response.status_code == 422
    assert "Idempotency-Key" in response.json()["detail"]


def test_the_idempotency_key_header_is_required(gateway):
    a, b = open_account(gateway), open_account(gateway)
    response = gateway.post("/v1/transfers", json=transfer_body(a, b, 1))
    assert response.status_code == 400


# -- concurrency and bookkeeping -------------------------------------------------------


def test_concurrent_transfers_never_overdraw(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 1_000_000)

    async def burst() -> list[httpx.Response]:
        async with httpx.AsyncClient(
            base_url=GATEWAY_URL, headers=auth_headers(), trust_env=False, timeout=10
        ) as client:
            return await asyncio.gather(
                *(
                    client.post("/v1/transfers", json=transfer_body(a, b, 300_000), headers=key())
                    for _ in range(10)
                )
            )

    accepted = asyncio.run(burst())
    outcomes = [wait_until_decided(gateway, r.json()["id"])["status"] for r in accepted]

    # ₩1,000,000 covers three transfers of ₩300,000, never a fourth.
    assert outcomes.count("COMPLETED") == 3
    assert outcomes.count("DECLINED") == 7
    assert balance(gateway, a) == 100_000
    assert balance(gateway, b) == 900_000


def test_the_books_balance(gateway):
    a, b = open_account(gateway), open_account(gateway)
    deposit(gateway, a, 5_000)
    response = gateway.post("/v1/transfers", json=transfer_body(a, b, 1_234), headers=key())
    wait_until_decided(gateway, response.json()["id"])

    trial = gateway.get("/v1/ledger/trial-balance").json()
    assert trial["balanced"] is True, trial
    assert trial["mismatches"] == []
    for totals in trial["currencies"]:
        assert totals["total_debits"] == totals["total_credits"]
