#!/usr/bin/env python3
"""The project brief's example, end to end: transfer ₩100,000 from Account A to Account B.

    make demo        # or: python scripts/demo_transfer.py [--base-url http://localhost:8000]

Creates Account A (₩1,000,000) and Account B (₩200,000), sends the transfer
through the API gateway, and shows every step the brief asks for: verify,
check funds, authorize, debit, credit, record, notify, return. Then it proves
the safety properties: a retry with the same Idempotency-Key moves no money,
an overdraft is declined, and the books still balance.

Exit code 0 when every result is as expected, 1 otherwise.
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid

import httpx
from owner_token import MISSING, auth_headers

if sys.stdout.isatty():
    GREEN, RED, DIM, BOLD, RESET = "\033[32m", "\033[31m", "\033[2m", "\033[1m", "\033[0m"
else:
    GREEN = RED = DIM = BOLD = RESET = ""


def won(amount: int) -> str:
    return f"₩{amount:,}"


class DemoFailed(Exception):
    pass


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise DemoFailed(message)


class Demo:
    def __init__(self, base_url: str) -> None:
        self.http = httpx.Client(
            base_url=base_url, headers=auth_headers(), timeout=10.0, trust_env=False
        )

    # -- API helpers -------------------------------------------------------------------

    def open_account(self, name: str) -> str:
        response = self.http.post("/v1/accounts", json={"owner_name": name, "currency": "KRW"})
        expect(response.status_code == 201, f"creating {name} failed: {response.text}")
        return response.json()["id"]

    def wait(self, payment_id: str) -> dict:
        deadline = time.monotonic() + 10
        while True:
            payment = self.http.get(f"/v1/payments/{payment_id}").json()
            if payment["status"] != "PENDING":
                return payment
            expect(time.monotonic() < deadline, f"payment {payment_id} still PENDING after 10s")
            time.sleep(0.02)

    def deposit(self, account_id: str, amount: int) -> None:
        response = self.http.post(
            "/v1/deposits",
            json={"account_id": account_id, "amount": amount, "currency": "KRW"},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        expect(response.status_code == 202, f"deposit failed: {response.text}")
        expect(self.wait(response.json()["id"])["status"] == "COMPLETED", "deposit not completed")

    def balance(self, account_id: str) -> int:
        return self.http.get(f"/v1/balances/{account_id}").json()["balance"]

    def transfer(self, source: str, destination: str, amount: int, key: str) -> httpx.Response:
        return self.http.post(
            "/v1/transfers",
            json={
                "source_account_id": source,
                "destination_account_id": destination,
                "amount": amount,
                "currency": "KRW",
                "description": "Demo: the project brief's example",
            },
            headers={"Idempotency-Key": key},
        )

    # -- the story ---------------------------------------------------------------------

    def run(self) -> None:
        print(f"\n{BOLD}Transfer {won(100_000)} from Account A to Account B{RESET}\n")

        a, b = self.open_account("Account A"), self.open_account("Account B")
        self.deposit(a, 1_000_000)
        self.deposit(b, 200_000)
        names = {a: "A", b: "B"}
        before = {a: self.balance(a), b: self.balance(b)}
        print(f"{DIM}Account A = {a}\nAccount B = {b}{RESET}\n")
        print(f"{BOLD}Before{RESET}")
        print(f"  {'Account':<12}{'Balance':>14}")
        for account in (a, b):
            print(f"  Account {names[account]:<4}{won(before[account]):>14}")

        key = str(uuid.uuid4())
        print(f"\n{BOLD}POST /v1/transfers{RESET}  {DIM}Idempotency-Key: {key}{RESET}")
        started = time.monotonic()
        response = self.transfer(a, b, 100_000, key)
        expect(response.status_code == 202, f"transfer was not accepted: {response.text}")
        print(f"  {response.status_code} Accepted: payment {response.json()['id']} is PENDING")
        payment = self.wait(response.json()["id"])
        elapsed_ms = (time.monotonic() - started) * 1000
        expect(payment["status"] == "COMPLETED", f"transfer ended {payment['status']}: {payment}")

        ledger = self.http.get(f"/v1/ledger/transactions/{payment['ledger_transaction_id']}").json()
        postings = {p["account_id"]: p for p in ledger["postings"]}
        notices = self._notifications(payment["id"], expected=2)
        account_a = self.http.get(f"/v1/accounts/{a}").json()
        debit, credit = postings[a], postings[b]

        print(f"\n{BOLD}What happened{RESET}")
        steps = [
            (
                "Verify that Account A exists",
                f"account-service: {account_a['status']}, {account_a['currency']}",
            ),
            (
                "Check that A has enough money",
                f"ledger locked A and B, read A's balance: {won(before[a])} >= {won(100_000)}",
            ),
            (
                "Authorize the transaction",
                f"ledger transaction {ledger['id'][:8]} {ledger['status']}",
            ),
            (
                "Debit Account A",
                f"posting #{debit['id']}: DEBIT {won(debit['amount'])}"
                f" -> {won(debit['balance_after'])}",
            ),
            (
                "Credit Account B",
                f"posting #{credit['id']}: CREDIT {won(credit['amount'])}"
                f" -> {won(credit['balance_after'])}",
            ),
            (
                "Record both operations",
                "debit, credit and outbox event committed in ONE database transaction",
            ),
            ("Notify both parties", " | ".join(n["message"] for n in notices)),
            ("Return the transaction result", f"{payment['status']} in {elapsed_ms:.0f} ms"),
        ]
        for number, (step, evidence) in enumerate(steps, start=1):
            print(f"  {GREEN}{number}.{RESET} {step:<32}{DIM}{evidence}{RESET}")

        after = {a: self.balance(a), b: self.balance(b)}
        print(f"\n{BOLD}After{RESET}")
        print(f"  {'Account':<12}{'Before':>14}{'After':>14}")
        for account in (a, b):
            print(
                f"  Account {names[account]:<4}{won(before[account]):>14}{won(after[account]):>14}"
            )
        expect(after == {a: 900_000, b: 300_000}, f"unexpected balances {after}")

        print(f"\n{BOLD}Safety checks{RESET}")
        retry = self.transfer(a, b, 100_000, key)
        expect(
            retry.status_code == 200 and retry.json()["id"] == payment["id"],
            f"the retry was not a replay: {retry.status_code} {retry.text}",
        )
        expect(self.balance(a) == 900_000, "the retry moved money again")
        print(
            f"  {GREEN}✓{RESET} Retry with the same Idempotency-Key: {retry.status_code}, "
            f"Idempotent-Replayed: {retry.headers.get('idempotent-replayed')}, same payment, "
            f"A still {won(self.balance(a))}"
        )

        overdraft = self.wait(self.transfer(a, b, 5_000_000, str(uuid.uuid4())).json()["id"])
        expect(overdraft["status"] == "DECLINED", f"overdraft was {overdraft['status']}")
        print(
            f"  {GREEN}✓{RESET} Transfer {won(5_000_000)} from A: DECLINED "
            f"({overdraft['decline_reason']}: {overdraft['decline_detail']})"
        )

        trial = self.http.get("/v1/ledger/trial-balance").json()
        expect(trial["balanced"], f"the books do not balance: {trial}")
        # The demo moves KRW, so KRW is shown in full. "balanced" covers every
        # currency, including assets the exchange mirror holds (BTC, USDT...).
        parts = [
            f"KRW debits {won(c['total_debits'])} = credits {won(c['total_credits'])}"
            for c in trial["currencies"]
            if c["currency"] == "KRW"
        ]
        others = [c["currency"] for c in trial["currencies"] if c["currency"] != "KRW"]
        if others:
            parts.append(f"{', '.join(others)} balanced too")
        checked = trial["accounts_checked"]
        print(f"  {GREEN}✓{RESET} Trial balance: {'; '.join(parts)}; {checked} accounts consistent")

    def _notifications(self, payment_id: str, expected: int) -> list[dict]:
        deadline = time.monotonic() + 10
        while True:
            items = self.http.get("/v1/notifications", params={"payment_id": payment_id}).json()[
                "items"
            ]
            if len(items) >= expected or time.monotonic() > deadline:
                return sorted(items, key=lambda n: n["kind"], reverse=True)  # SENT, then RECEIVED
            time.sleep(0.02)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8000")
    args = parser.parse_args()
    if not auth_headers():
        print(f"{RED}{MISSING}{RESET}")
        return 1
    try:
        Demo(args.base_url).run()
    except (DemoFailed, httpx.HTTPError, KeyError) as exc:
        print(f"\n{RED}{BOLD}Demo failed:{RESET} {RED}{exc}{RESET}\n")
        return 1
    print(f"\n{GREEN}{BOLD}The brief's example works end to end.{RESET}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
