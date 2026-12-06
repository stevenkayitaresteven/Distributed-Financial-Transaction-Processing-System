#!/usr/bin/env python3
"""Verify that every infrastructure component communicates correctly.

Runs against the API gateway (the stack must be up: ``make up``) and checks
each path through the system:

  1. gateway is alive
  *  it answers only its owner: no credentials 401, a foreign Host 400, a
     cross-site write 403; the services publish no port that bypasses it
  2. gateway -> every service -> its PostgreSQL schema + Redis (aggregated health)
  3. each service is pinned to its own schema; Redis persistence (AOF) is on
  4. gateway -> account-service -> PostgreSQL: write, then read back
  5. request IDs propagate gateway -> service -> response
  6. invalid input is rejected (422) and unknown routes return 404
  7. payment-service -> Redis Streams -> ledger, risk and notification consumer groups
  8. a payment through the transactional outbox: payment -> ledger -> payment ->
     notification, with balances and the trial balance checked
  9. risk-service scored that payment (rules engine, shadow mode)
 10. exchange-service: when Binance is configured (testnet, live, or the fake
     Binance override), the signer's key is unlocked and the mirrored account
     reconciles with the ledger
 *  the audit logs (sign-ins, exchange, the signer's key use) are intact hash chains
 11. the dashboard: nginx serves the app and proxies the gateway, the live
     WebSocket included (skip with --skip-dashboard)

DFTPS is private, so this calls the gateway as its owner: with the API token
that ``make owner`` wrote to ``.dftps/api-token`` (or ``DFTPS_API_TOKEN``).

Exit code 0 when everything passes, 1 otherwise. Usage:

    python scripts/verify_infrastructure.py [--base-url http://localhost:8000] [--wait 60]
        [--dashboard-url http://localhost:3000 | --skip-dashboard]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from owner_token import MISSING, auth_headers
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

EXPECTED_SCHEMAS = {
    "account-service": "accounts",
    "payment-service": "payments",
    "ledger-service": "ledger",
    "risk-service": "risk",
    "settlement-service": "settlement",
    "notification-service": "notifications",
    "exchange-service": "exchange",
}

if sys.stdout.isatty():
    GREEN, RED, DIM, BOLD, RESET = "\033[32m", "\033[31m", "\033[2m", "\033[1m", "\033[0m"
else:  # plain output for CI logs and files
    GREEN = RED = DIM = BOLD = RESET = ""


class CheckFailed(Exception):
    pass


@dataclass
class Result:
    name: str
    passed: bool
    detail: str


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


class Verifier:
    def __init__(self, base_url: str, wait_seconds: float, dashboard_url: str) -> None:
        self.headers = auth_headers()
        self.client = httpx.Client(
            base_url=base_url, headers=self.headers, timeout=10.0, trust_env=False
        )
        self.dashboard = httpx.Client(
            base_url=dashboard_url, headers=self.headers, timeout=10.0, trust_env=False
        )
        # Someone who is not the owner: no credentials at all.
        self.anonymous = httpx.Client(base_url=base_url, timeout=10.0, trust_env=False)
        self.wait_seconds = wait_seconds
        self.results: list[Result] = []
        self.system: dict | None = None
        self.transfer_id: str | None = None

    def run(self, name: str, check: Callable[[], str]) -> None:
        try:
            detail = check()
            self.results.append(Result(name, True, detail))
            print(f"  {GREEN}PASS{RESET}  {name} {DIM}{detail}{RESET}")
        except (
            CheckFailed,
            httpx.HTTPError,
            KeyError,
            ValueError,
            OSError,
            WebSocketException,
        ) as exc:
            self.results.append(Result(name, False, str(exc)))
            print(f"  {RED}FAIL{RESET}  {name}\n        {RED}{exc}{RESET}")

    # -- checks -------------------------------------------------------------------

    def gateway_alive(self) -> str:
        deadline = time.monotonic() + self.wait_seconds
        while True:
            try:
                response = self.client.get("/health/live")
                response.raise_for_status()
                return f"api-gateway v{response.json()['version']}"
            except httpx.HTTPError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(2)

    def owner_only(self) -> str:
        session = self.client.get("/v1/auth/session").json()
        expect(
            session.get("authenticated") is True and session.get("via") == "token",
            "the gateway refused the API token in .dftps/api-token: make owner-token",
        )
        for path in ("/v1/accounts", "/health/system", "/v1/exchange/status"):
            status = self.anonymous.get(path).status_code
            expect(status == 401, f"GET {path} without credentials returned {status}, not 401")
        foreign = self.anonymous.get("/health/live", headers={"Host": "dftps.example.com"})
        expect(foreign.status_code == 400, f"a foreign Host got {foreign.status_code}, not 400")
        cross_site = self.anonymous.post(
            "/v1/accounts",
            json={"owner_name": "x", "currency": "KRW"},
            headers={"Origin": "https://attacker.example"},
        )
        expect(
            cross_site.status_code == 403,
            f"a cross-site POST got {cross_site.status_code}, not 403",
        )
        exposed = [port for port in range(8001, 8008) if _is_dftps_service(port)]
        expect(
            not exposed,
            f"services answer on 127.0.0.1:{exposed} without the sign-in: "
            "recreate the stack with make up",
        )
        return "anonymous 401 · foreign Host 400 · cross-site 403 · services not published"

    def system_health(self) -> str:
        deadline = time.monotonic() + self.wait_seconds
        while True:
            response = self.client.get("/health/system")
            self.system = response.json()
            if response.status_code == 200 or time.monotonic() >= deadline:
                break
            time.sleep(2)

        lines = []
        for name, probe in self.system["services"].items():
            deps = (probe.get("report") or {}).get("dependencies", {})
            dep_text = ", ".join(
                f"{dep}={info['status']} ({info['latency_ms']}ms)" for dep, info in deps.items()
            )
            marker = GREEN + "ok  " if probe["status"] == "ok" else RED + "DOWN"
            lines.append(f"        {marker}{RESET} {name:<22} {dep_text or probe.get('error')}")
        print("\n".join(lines))
        expect(
            self.system["status"] == "ok",
            f"system status is {self.system['status']} (see services above)",
        )
        return f"{len(self.system['services'])} services + gateway healthy"

    def schema_isolation(self) -> str:
        expect(self.system is not None, "system health was not fetched")
        for service, schema in EXPECTED_SCHEMAS.items():
            report = self.system["services"][service]["report"]
            actual = report["dependencies"]["postgres"]["details"]["schema"]
            expect(actual == schema, f"{service} uses schema {actual!r}, expected {schema!r}")
        redis = self.system["gateway"]["dependencies"]["redis"]["details"]
        expect(redis.get("aof_enabled") is True, "Redis append-only persistence is disabled")
        version = redis.get("redis_version")
        return f"{len(EXPECTED_SCHEMAS)} schemas isolated; Redis {version} with AOF on"

    def postgres_roundtrip(self) -> str:
        owner = f"verify-{uuid.uuid4().hex[:8]}"
        created = self.client.post("/v1/accounts", json={"owner_name": owner, "currency": "KRW"})
        expect(created.status_code == 201, f"create returned {created.status_code}: {created.text}")
        account = created.json()
        expect(
            created.headers.get("location") == f"/v1/accounts/{account['id']}",
            "missing Location header",
        )
        fetched = self.client.get(f"/v1/accounts/{account['id']}")
        expect(fetched.status_code == 200, f"read returned {fetched.status_code}")
        expect(fetched.json() == account, "read-back does not match what was written")
        return f"account {account['id']} written and read back"

    def request_id_propagation(self) -> str:
        request_id = f"verify-{uuid.uuid4().hex}"
        response = self.client.get("/v1/accounts?limit=1", headers={"X-Request-ID": request_id})
        expect(response.status_code == 200, f"list returned {response.status_code}")
        expect(response.headers.get("x-request-id") == request_id, "request ID not echoed")
        expect(
            response.headers.get("x-upstream-service") == "account-service",
            "response did not come from account-service",
        )
        return "X-Request-ID echoed through gateway -> account-service"

    def input_validation(self) -> str:
        bad = self.client.post("/v1/accounts", json={"owner_name": "x", "currency": "XYZ"})
        expect(bad.status_code == 422, f"invalid currency returned {bad.status_code}, expected 422")
        missing = self.client.get(f"/v1/accounts/{uuid.uuid4()}")
        expect(missing.status_code == 404, f"unknown account returned {missing.status_code}")
        unknown = self.client.get("/v1/no-such-resource")
        expect(unknown.status_code == 404, f"unknown route returned {unknown.status_code}")
        return "422 on bad currency, 404 on unknown account and route"

    def event_bus_fanout(self) -> str:
        published = self.client.post("/v1/diagnostics/events")
        expect(
            published.status_code == 202,
            f"publish returned {published.status_code} (is DIAGNOSTICS_ENABLED=true?)",
        )
        event_id = published.json()["event_id"]
        started = time.monotonic()
        receipts: dict = {}
        while time.monotonic() - started < 10:
            receipts = self.client.get(f"/v1/diagnostics/events/{event_id}").json()
            if receipts["complete"]:
                lags = ", ".join(
                    f"{svc}={info['lag_ms']}ms" for svc, info in receipts["received_by"].items()
                )
                return f"consumed by all groups ({lags})"
            time.sleep(0.2)
        raise CheckFailed(
            f"consumers never received event {event_id}: missing {receipts['missing']}"
        )

    def payment_flow(self) -> str:
        accounts = []
        for name in ("verify-payer", "verify-payee"):
            response = self.client.post("/v1/accounts", json={"owner_name": name})
            expect(response.status_code == 201, f"create account returned {response.status_code}")
            accounts.append(response.json()["id"])
        payer, payee = accounts
        started = time.monotonic()
        deposit = self._settle(
            "/v1/deposits", {"account_id": payer, "amount": 1_000, "currency": "KRW"}
        )
        expect(deposit["status"] == "COMPLETED", f"deposit ended {deposit['status']}")
        transfer = self._settle(
            "/v1/transfers",
            {
                "source_account_id": payer,
                "destination_account_id": payee,
                "amount": 400,
                "currency": "KRW",
            },
        )
        expect(transfer["status"] == "COMPLETED", f"transfer ended {transfer['status']}")
        self.transfer_id = transfer["id"]
        elapsed_ms = (time.monotonic() - started) * 1000

        balances = [self.client.get(f"/v1/balances/{a}").json()["balance"] for a in accounts]
        expect(balances == [600, 400], f"balances are {balances}, expected [600, 400]")
        deadline = time.monotonic() + 10
        notified = 0
        while time.monotonic() < deadline and notified < 2:
            notified = len(
                self.client.get("/v1/notifications", params={"payment_id": transfer["id"]}).json()[
                    "items"
                ]
            )
            time.sleep(0.05)
        expect(notified == 2, f"{notified} of 2 parties notified")
        trial = self.client.get("/v1/ledger/trial-balance").json()
        expect(trial["balanced"], f"ledger does not balance: {trial}")
        return f"deposit + transfer completed in {elapsed_ms:.0f}ms; 2 notified; books balance"

    def risk_scoring(self) -> str:
        expect(self.transfer_id is not None, "no payment to look up (the payment flow failed)")
        deadline = time.monotonic() + 10
        while True:
            response = self.client.get(f"/v1/risk/assessments/{self.transfer_id}")
            if response.status_code == 200:
                break
            expect(
                time.monotonic() < deadline,
                f"no risk assessment after 10s ({response.status_code})",
            )
            time.sleep(0.1)
        assessment = response.json()
        expect(assessment["shadow_mode"], "risk engine is blocking payments, expected shadow mode")
        return (
            f"{assessment['model_version']}: score {assessment['score']:.2f} "
            f"({assessment['level']}), recommendation: {assessment['recommendation']}"
        )

    def exchange_mirror(self) -> str:
        status = self.client.get("/v1/exchange/status")
        expect(status.status_code == 200, f"/v1/exchange/status returned {status.status_code}")
        body = status.json()
        problem = body.get("config_error")
        expect(not problem, f"Binance settings in .env: {problem}")
        if not body["configured"]:
            return f"Binance {body['environment']}: not configured, nothing to reconcile"
        deadline = time.monotonic() + self.wait_seconds
        while True:
            reconciliation = body.get("reconciliation") or {}
            connection = body.get("connection") or {}
            key = body.get("key") or {}
            expect(
                key.get("locked") is not True,
                "the Binance key is locked (it is after every start): make binance-unlock",
            )
            last = (body.get("sync") or {}).get("last") or {}
            # The key as the signer describes it now. A run from before it was made or
            # unlocked says NO_SIGNER or LOCKED; the engine checks the signer every few
            # seconds and syncs once the key is usable, so wait for that run.
            usable = (
                bool(key.get("key_type") and key.get("fingerprint")) and key.get("locked") is False
            )
            waiting_for_key = last.get("outcome") in {"NO_SIGNER", "LOCKED"}
            expect(
                usable or last.get("outcome") != "NO_SIGNER",
                f"no usable Binance key: {last.get('detail')}",
            )
            if reconciliation.get("status") == "MATCHED" and not waiting_for_key:
                return (
                    f"Binance {body['environment']}: {reconciliation['assets_checked']} assets "
                    f"reconciled with the ledger, user stream "
                    f"{(body.get('user_stream') or {}).get('state', 'off')}"
                )
            expect(
                connection.get("status") != "BLOCKED",
                f"Binance key refused: {connection.get('status_detail')}",
            )
            expect(
                reconciliation.get("status") != "MISMATCH",
                f"ledger and Binance disagree on {reconciliation.get('mismatched_assets')}",
            )
            expect(
                time.monotonic() < deadline,
                f"not reconciled after {self.wait_seconds:.0f}s: "
                f"connection {connection.get('status')}, reconciliation "
                f"{reconciliation.get('status')}, last sync {last.get('outcome')}: "
                f"{last.get('detail')}",
            )
            time.sleep(1)
            body = self.client.get("/v1/exchange/status").json()

    def audit_logs(self) -> str:
        owner = self.client.get("/v1/audit", params={"limit": 1})
        expect(owner.status_code == 200, f"/v1/audit returned {owner.status_code}")
        chains = {"sign-ins": owner.json()["chain"]}
        exchange = self.client.get("/v1/exchange/audit", params={"limit": 1})
        if exchange.status_code == 200:
            body = exchange.json()
            chains["exchange"] = body["exchange"]["chain"]
            if body["signer"]["available"]:
                chains["key use"] = body["signer"]["chain"]
        for name, chain in chains.items():
            expect(
                chain["intact"],
                f"the {name} log changed at entry {chain['first_bad_seq']}: {chain['problem']}",
            )
        return ", ".join(f"{name} {chain['entries']} entries" for name, chain in chains.items()) + (
            ": all intact (make audit checks every entry)"
        )

    def dashboard_proxy(self) -> str:
        expect(self.dashboard.get("/healthz").text.strip() == "ok", "nginx /healthz did not answer")
        page = self.dashboard.get("/transfers")  # a client-side route: served the app shell
        expect(page.status_code == 200, f"GET /transfers returned {page.status_code}")
        expect('<div id="root">' in page.text, "the app shell was not served")
        csp = page.headers.get("content-security-policy", "")
        expect("script-src 'self'" in csp, "no Content-Security-Policy on the app shell")
        api = self.dashboard.get("/v1/system/streams")
        expect(api.status_code == 200, f"API through the dashboard returned {api.status_code}")
        ws_url = str(self.dashboard.base_url).rstrip("/").replace("http", "ws", 1)
        with connect(
            f"{ws_url}/v1/events/live",
            additional_headers=self.headers,
            open_timeout=5,
            proxy=None,
        ) as socket:
            hello = json.loads(socket.recv(timeout=5))
        expect(hello.get("type") == "hello", f"live feed opened with {hello!r}")
        return f"app shell + API + live WebSocket via {self.dashboard.base_url}"

    def _settle(self, path: str, body: dict) -> dict:
        response = self.client.post(path, json=body, headers={"Idempotency-Key": str(uuid.uuid4())})
        expect(response.status_code == 202, f"POST {path} returned {response.status_code}")
        payment_id = response.json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            payment = self.client.get(f"/v1/payments/{payment_id}").json()
            if payment["status"] != "PENDING":
                return payment
            time.sleep(0.05)
        raise CheckFailed(f"payment {payment_id} still PENDING after 10s: is the outbox relay up?")


def _is_dftps_service(port: int) -> bool:
    """Whether a DFTPS service answers on this port of this computer (it must not:
    only the gateway, which checks for the owner, is published)."""
    try:
        response = httpx.get(f"http://127.0.0.1:{port}/health/live", timeout=1.0, trust_env=False)
        return "service" in response.json()
    except (httpx.HTTPError, ValueError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument(
        "--wait", type=float, default=60.0, help="seconds to wait for the stack to become healthy"
    )
    parser.add_argument(
        "--dashboard-url",
        default=f"http://localhost:{os.environ.get('DASHBOARD_PORT', '3000')}",
    )
    parser.add_argument("--skip-dashboard", action="store_true", help="the stack runs without it")
    args = parser.parse_args()

    print(f"\n{BOLD}Verifying infrastructure at {args.base_url}{RESET}\n")
    if not auth_headers():
        print(f"  {RED}{MISSING}{RESET}\n")
        return 1
    verifier = Verifier(args.base_url, args.wait, args.dashboard_url)
    verifier.run("Gateway liveness", verifier.gateway_alive)
    verifier.run("Owner only (sign-in required everywhere)", verifier.owner_only)
    verifier.run("System health (gateway -> services -> Postgres/Redis)", verifier.system_health)
    verifier.run("Schema-per-service isolation + Redis durability", verifier.schema_isolation)
    verifier.run("PostgreSQL write/read via gateway", verifier.postgres_roundtrip)
    verifier.run("Request ID propagation", verifier.request_id_propagation)
    verifier.run("Input validation and routing errors", verifier.input_validation)
    verifier.run("Redis Streams fan-out (payment -> 3 consumers)", verifier.event_bus_fanout)
    verifier.run(
        "Payment flow (outbox -> ledger -> payment -> notification)", verifier.payment_flow
    )
    verifier.run("Risk engine scores the payment (shadow mode)", verifier.risk_scoring)
    verifier.run("Exchange mirror (Binance -> ledger, reconciled)", verifier.exchange_mirror)
    verifier.run("Audit logs (hash chains intact)", verifier.audit_logs)
    if not args.skip_dashboard:
        verifier.run(
            "Dashboard (nginx -> gateway, same-origin WebSocket)", verifier.dashboard_proxy
        )

    failed = [result for result in verifier.results if not result.passed]
    passed = len(verifier.results) - len(failed)
    colour = GREEN if not failed else RED
    print(f"\n{colour}{BOLD}{passed}/{len(verifier.results)} checks passed{RESET}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
