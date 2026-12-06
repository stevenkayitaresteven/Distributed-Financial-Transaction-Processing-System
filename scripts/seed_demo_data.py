#!/usr/bin/env python3
"""Fill a fresh stack with believable activity, so the dashboard has something to show.

    make seed        # or: python scripts/seed_demo_data.py [--base-url http://localhost:8000]

Everything goes through the API gateway, exactly as a client would send it, so
every payment is scored, posted, settled and notified by the real services:

  * 14 customer accounts (12 in KRW, 2 in USD), funded by deposits
  * ordinary transfers between them, with log-normal amounts
  * signals for the risk engine (shadow mode): large transfers to new
    recipients, a burst of payments from one account, and an amount far above
    an account's usual payment
  * declines: transfers larger than the balance, and one to a frozen account

The names are invented. Each run adds a new set of accounts; `make clean` starts
over. Exit code 0 when every payment ends the way it was meant to, 1 otherwise.
"""

from __future__ import annotations

import argparse
import random
import sys
import time
import uuid
from dataclasses import dataclass

import httpx
from owner_token import MISSING, auth_headers

if sys.stdout.isatty():
    GREEN, RED, DIM, BOLD, RESET = "\033[32m", "\033[31m", "\033[2m", "\033[1m", "\033[0m"
else:
    GREEN = RED = DIM = BOLD = RESET = ""

KRW_OWNERS = [
    "Hanbit Bakery",
    "Blue Harbor Logistics",
    "Seoul Print Works",
    "Jeju Green Tea Co.",
    "Namsan Design Studio",
    "Daejeon Robotics Lab",
    "Kim Ji-woo",
    "Park Seo-yeon",
    "Lee Min-ho",
    "Choi Yuna",
    "Han River Rentals",
    "Busan Fresh Market",
]
USD_OWNERS = ["Pacific Parts Inc.", "Lantern Software LLC"]


class SeedFailed(Exception):
    pass


@dataclass
class Account:
    id: str
    owner: str
    currency: str


class Seeder:
    def __init__(self, base_url: str, rng: random.Random) -> None:
        self.http = httpx.Client(
            base_url=base_url, headers=auth_headers(), timeout=10.0, trust_env=False
        )
        self.rng = rng
        self.outcomes: dict[str, int] = {"COMPLETED": 0, "DECLINED": 0}
        self.unexpected: list[str] = []

    # -- API -----------------------------------------------------------------------------

    def open(self, owner: str, currency: str) -> Account:
        response = self.http.post("/v1/accounts", json={"owner_name": owner, "currency": currency})
        if response.status_code != 201:
            raise SeedFailed(f"opening {owner}: {response.status_code} {response.text}")
        return Account(response.json()["id"], owner, currency)

    def _post(self, path: str, body: dict) -> str:
        response = self.http.post(path, json=body, headers={"Idempotency-Key": str(uuid.uuid4())})
        if response.status_code not in (201, 202):
            raise SeedFailed(f"POST {path}: {response.status_code} {response.text}")
        return response.json()["id"]

    def _settle(self, payment_id: str) -> dict:
        deadline = time.monotonic() + 10
        while True:
            payment = self.http.get(f"/v1/payments/{payment_id}").json()
            if payment["status"] != "PENDING":
                self.outcomes[payment["status"]] += 1
                return payment
            if time.monotonic() > deadline:
                raise SeedFailed(f"payment {payment_id} still PENDING after 10s")
            time.sleep(0.03)

    def deposit(self, account: Account, amount: int) -> None:
        body = {"account_id": account.id, "amount": amount, "currency": account.currency}
        self._expect(self._settle(self._post("/v1/deposits", body)), "COMPLETED", "deposit")

    def transfer(
        self,
        source: Account,
        destination: Account,
        amount: int,
        description: str,
        expected: str = "COMPLETED",
        wait: bool = True,
    ) -> str:
        body = {
            "source_account_id": source.id,
            "destination_account_id": destination.id,
            "amount": amount,
            "currency": source.currency,
            "description": description,
        }
        payment_id = self._post("/v1/transfers", body)
        if wait:
            self._expect(self._settle(payment_id), expected, description)
        return payment_id

    def _expect(self, payment: dict, status: str, what: str) -> None:
        if payment["status"] != status:
            reason = payment.get("decline_reason") or ""
            self.unexpected.append(f"{what}: {payment['status']} {reason}, expected {status}")

    def freeze(self, account: Account) -> None:
        response = self.http.patch(f"/v1/accounts/{account.id}", json={"status": "FROZEN"})
        if response.status_code != 200:
            raise SeedFailed(f"freezing {account.owner}: {response.text}")

    # -- the story -----------------------------------------------------------------------

    def amount(self, median: int, spread: float = 0.9, step: int = 100) -> int:
        return max(step, round(self.rng.lognormvariate(0, spread) * median / step) * step)

    def run(self) -> None:
        krw = [self.open(owner, "KRW") for owner in KRW_OWNERS]
        usd = [self.open(owner, "USD") for owner in USD_OWNERS]
        step("Opened", f"{len(krw)} KRW and {len(usd)} USD accounts")

        for account in krw:
            # Below the ₩5,000,000 review threshold, so funding itself is not flagged.
            self.deposit(account, min(4_800_000, self.amount(3_000_000, 0.3, 10_000)))
        for account in usd:
            self.deposit(account, self.amount(400_000, 0.15, 100))  # cents: about $4,000
        step("Funded", "one deposit each")

        # Ordinary traffic. The risk engine counts an account's payments over 60 s
        # (its deposit included) and flags 5 or more, and this script runs in
        # seconds, so ordinary senders make at most 3 transfers each.
        bakery, logistics, studio, robotics = krw[0], krw[1], krw[4], krw[5]
        rentals, quiet = krw[10], krw[11]
        senders = [krw[i] for i in (0, 2, 3, 6, 7) for _ in range(3)]
        senders += [krw[i] for i in (8, 9) for _ in range(2)]  # each declines once later
        self.rng.shuffle(senders)
        purposes = ["Invoice", "Supplies", "Rent share", "Catering", "Refund", "Consulting"]
        for n, source in enumerate(senders):
            destination = self.rng.choice([a for a in krw if a not in (source, quiet)])
            purpose = f"{self.rng.choice(purposes)} #{n + 1}"
            self.transfer(source, destination, self.amount(120_000), purpose)
        for n in range(6):
            a, b = (usd[0], usd[1]) if n % 2 == 0 else (usd[1], usd[0])
            self.transfer(a, b, self.amount(30_000, 0.6, 100), f"USD invoice #{n + 1}")
        step("Ordinary traffic", f"{len(senders)} KRW and 6 USD transfers")

        # Risk signals. The engine only scores (shadow mode): these still complete.
        self.deposit(robotics, 7_500_000)  # a grant arrives: large deposits are scored too
        self.deposit(logistics, 6_000_000)
        self.transfer(robotics, quiet, 6_200_000, "Lab equipment (large, new recipient)")
        self.transfer(logistics, quiet, 5_400_000, "Fleet deposit (large, new recipient)")
        for n in range(7):  # a burst: 7 payouts in a few seconds
            recipient = self.rng.choice(krw[6:10])
            self.transfer(studio, recipient, self.amount(40_000), f"Payout {n + 1}")
        for n in range(3):  # a habit of small payments, then one far above it
            self.transfer(rentals, bakery, 20_000 + n * 1_000, f"Breakfast order {n + 1}")
        self.transfer(rentals, bakery, 900_000, "Catering (unusually large for this account)")
        step("Risk signals", "large amounts, a burst, an amount spike")

        # Declines: the ledger refuses an overdraft; intake refuses a frozen account.
        poor = krw[8]
        balance = self.http.get(f"/v1/balances/{poor.id}").json()["balance"]
        self.transfer(poor, bakery, balance + 1_000_000, "More than the balance", "DECLINED")
        self.transfer(krw[9], krw[6], 99_000_000, "Far more than the balance", "DECLINED")
        self.freeze(krw[3])
        self.transfer(robotics, krw[3], 50_000, "To a frozen account", "DECLINED")
        step("Declines", "2 insufficient funds, 1 frozen recipient")


def step(title: str, detail: str) -> None:
    print(f"  {GREEN}✓{RESET} {title:<18}{DIM}{detail}{RESET}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--seed", type=int, default=7, help="random seed for amounts and pairs")
    args = parser.parse_args()
    if not auth_headers():
        print(f"{RED}{MISSING}{RESET}")
        return 1

    print(f"\n{BOLD}Seeding demo data through {args.base_url}{RESET}\n")
    seeder = Seeder(args.base_url, random.Random(args.seed))
    started = time.monotonic()
    try:
        seeder.run()
    except (SeedFailed, httpx.HTTPError) as exc:
        print(f"\n{RED}Seeding stopped: {exc}{RESET}\n")
        return 1
    for problem in seeder.unexpected:
        print(f"  {RED}✗ {problem}{RESET}")
    done = seeder.outcomes
    print(
        f"\n{BOLD}{done['COMPLETED']} completed, {done['DECLINED']} declined "
        f"in {time.monotonic() - started:.1f}s.{RESET} Open the dashboard: http://localhost:3000\n"
    )
    return 1 if seeder.unexpected else 0


if __name__ == "__main__":
    sys.exit(main())
