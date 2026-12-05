# Distributed Financial Transaction Processing System

Distributed systems. API communication. Cryptographic authentication. Transaction state
management. Fraud detection using machine learning. Financial settlement. Fault tolerance.
Event-driven architecture.

An event-driven, microservice platform that moves money safely. You can create accounts,
initiate payments and transfers, authorize or decline them, process them asynchronously,
maintain balances, detect fraud, refund, record every operation in a double-entry ledger,
and reconcile against settlement records.

> **Status: Phase 2 complete (money movement).** Deposits and transfers run end to end:
> idempotent intake, a double-entry ledger that is the only source of balances, a
> transactional outbox to Redis Streams, and notifications to both parties.
> `make demo` runs the project brief's ₩100,000 example. Phase 3 adds risk scoring and a
> PyTorch fraud model.

---

## Architecture

```
                 CLIENT APPLICATION
                  React / TypeScript
                         |
                         v
                    API GATEWAY                  :8000  (only public entry point)
                         |
          +--------------+--------------+
          |              |              |
          v              v              v
    PAYMENT SERVICE  ACCOUNT SERVICE  AUTH SERVICE*
          |              |              |
          +--------------+--------------+
                         |
                         v
                  MESSAGE BROKER
                   Redis Streams
                         |
          +--------------+--------------+
          |              |              |
          v              v              v
    LEDGER SERVICE  RISK ENGINE    NOTIFICATION
          |              |              |
          v              v              v
      PostgreSQL     PostgreSQL      Webhooks
          |
          v
    SETTLEMENT SERVICE
          |
          v
    RECONCILIATION ENGINE

    * JWT auth is introduced at the gateway in a later phase.
```

| Service | Port (localhost) | PostgreSQL schema | Responsibility |
|---|---:|---|---|
| `api-gateway` | 8000 | n/a | Routes `/v1/*`, aggregates system health |
| `account-service` | 8001 | `accounts` | Accounts and their status; publishes `account.opened` |
| `payment-service` | 8002 | `payments` | Transfers and deposits: idempotency keys, intake checks, payment state machine |
| `ledger-service` | 8003 | `ledger` | Double-entry journal; authorizes funds; the only source of balances |
| `risk-service` | 8004 | `risk` | Fraud detection (Phase 3) |
| `settlement-service` | 8005 | `settlement` | Settlement and reconciliation (later phase) |
| `notification-service` | 8006 | `notifications` | Tells both parties what happened (webhooks later) |

Every service serves interactive API docs at `http://localhost:<port>/docs`.

### Technology

| Layer | Technology | Purpose |
|---|---|---|
| Backend | Python 3.13 + FastAPI | Financial APIs |
| Database | PostgreSQL 16 | Persistent financial records |
| Message broker | Redis 7 Streams | Asynchronous communication |
| ORM / migrations | SQLAlchemy 2 (async, asyncpg) + Alembic | Database operations |
| Validation | Pydantic 2 + pydantic-settings | Data and config validation |
| Containerization | Docker + Compose | Service deployment |
| Testing | Pytest | Automated testing |
| Later phases | React + TS, JWT, Prometheus + Grafana, PyTorch | Dashboard, auth, monitoring, fraud ML |

---

## Quick start

Prerequisites: Docker with Compose v2, `make`, and Python 3.11+ for the local tooling
(the services themselves run Python 3.13 inside Docker). With conda you can use any
environment on 3.11 or newer; `PYTHON=python3.13 make venv` picks a specific interpreter.

```bash
make venv                       # 1. create .venv and install pinned dependencies
make env                        # 2. create .env from .env.example (optional; defaults work)
make up                         # 3. build images, migrate, start everything, wait until healthy
make verify                     # 4. prove every component communicates correctly
make demo                       # 5. the brief's example: transfer ₩100,000 from A to B
```

`make verify` output:

```
  PASS  Gateway liveness api-gateway v0.1.0
        ok   account-service        postgres=ok (2.56ms), redis=ok (2.03ms), outbox=ok (2.11ms)
        ok   payment-service        postgres=ok (6.08ms), redis=ok (5.41ms), consumer:dfps.ledger=ok, outbox=ok (5.77ms)
        ok   ledger-service         postgres=ok (2.44ms), redis=ok (1.8ms), consumer:dfps.payments=ok, consumer:dfps.accounts=ok, consumer:dfps.diagnostics=ok, outbox=ok (2.12ms)
        ok   risk-service           postgres=ok (4.19ms), redis=ok (1.4ms), consumer:dfps.diagnostics=ok
        ok   settlement-service     postgres=ok (1.45ms), redis=ok (1.65ms)
        ok   notification-service   postgres=ok (4.31ms), redis=ok (3.14ms), consumer:dfps.payments=ok, consumer:dfps.diagnostics=ok
  PASS  System health (gateway -> services -> Postgres/Redis) 6 services + gateway healthy
  PASS  Schema-per-service isolation + Redis durability 6 schemas isolated; Redis 7.4.12 with AOF on
  PASS  PostgreSQL write/read via gateway account 2d4b... written and read back
  PASS  Request ID propagation X-Request-ID echoed through gateway -> account-service
  PASS  Input validation and routing errors 422 on bad currency, 404 on unknown account and route
  PASS  Redis Streams fan-out (payment -> 3 consumers) consumed by all groups (~0.7ms each)
  PASS  Payment flow (outbox -> ledger -> payment -> notification) deposit + transfer completed in 156ms; 2 notified; books balance

8/8 checks passed
```

`make demo` output (account and payment IDs shortened):

```
Transfer ₩100,000 from Account A to Account B

Before
  Account            Balance
  Account A       ₩1,000,000
  Account B         ₩200,000

POST /v1/transfers  Idempotency-Key: 9bdcdbfa-...
  202 Accepted: payment 8df33a56-... is PENDING

What happened
  1. Verify that Account A exists    account-service: ACTIVE, KRW
  2. Check that A has enough money   ledger locked A and B, read A's balance: ₩1,000,000 >= ₩100,000
  3. Authorize the transaction       ledger transaction 95454059 POSTED
  4. Debit Account A                 posting #147: DEBIT ₩100,000 -> ₩900,000
  5. Credit Account B                posting #148: CREDIT ₩100,000 -> ₩300,000
  6. Record both operations          debit, credit and outbox event committed in ONE database transaction
  7. Notify both parties             You sent ₩100,000 to account f1e396bb. New balance: ₩900,000. | You received ₩100,000 from account 8a11cdbe. New balance: ₩300,000.
  8. Return the transaction result   COMPLETED in 54 ms

After
  Account             Before         After
  Account A       ₩1,000,000      ₩900,000
  Account B         ₩200,000      ₩300,000

Safety checks
  ✓ Retry with the same Idempotency-Key: 200, Idempotent-Replayed: true, same payment, A still ₩900,000
  ✓ Transfer ₩5,000,000 from A: DECLINED (INSUFFICIENT_FUNDS: balance ₩900,000 is less than ₩5,000,000)
  ✓ Trial balance: KRW debits ₩14,695,034 = credits ₩14,695,034; 38 accounts consistent

The brief's example works end to end.
```

Try it by hand:

```bash
curl -s localhost:8000/health/system | python -m json.tool
```

```bash
curl -s -X POST localhost:8000/v1/accounts -H 'content-type: application/json' \
     -d '{"owner_name": "Account A", "currency": "KRW"}'
```

```bash
curl -si -X POST localhost:8000/v1/transfers -H 'content-type: application/json' \
     -H 'Idempotency-Key: my-first-transfer' \
     -d '{"source_account_id": "<A>", "destination_account_id": "<B>", "amount": 100000, "currency": "KRW"}'
```

Other targets: `make ps`, `make logs`, `make psql`, `make redis-cli`, `make migrate`,
`make down`, `make clean` (also deletes volumes). Run `make help` for the list.

### Python virtual environment

One venv at the repository root (`.venv`) serves all services during local development,
because they share the `shared/` package and one pinned `requirements.txt`. In Docker,
each service runs in its own isolated container built from the same image.
`scripts/setup_venv.sh` (what `make venv` runs) checks the Python version, creates the venv
and installs `requirements-dev.txt`.

Run a single service from the venv against the Compose databases:

```bash
source .venv/bin/activate
set -a; [ -f .env ] && source .env; set +a      # load your ports/password, if you made a .env
docker compose up -d postgres redis
DATABASE_URL="postgresql+asyncpg://fintech:${POSTGRES_PASSWORD:-fintech_dev_password}@localhost:${POSTGRES_PORT:-15432}/fintech" \
REDIS_URL="redis://localhost:${REDIS_PORT:-16379}/0" \
  uvicorn services.ledger_service.app.main:app --port 8103 --reload
```

Postgres and Redis are published on host ports **15432** and **16379** by default, not
5432/6379, so they never clash with a Postgres or Redis installed directly on your machine.

### Building behind a TLS-intercepting proxy

If `pip install` in the image build fails with `CERTIFICATE_VERIFY_FAILED`, a corporate
proxy is re-signing TLS. Pass its CA bundle as a BuildKit secret. It is never stored in
an image layer.

```bash
docker build --secret id=extra_ca,src=/path/to/ca-bundle.pem \
  -f infrastructure/docker/Dockerfile.python-service -t dfps/python-service:dev .
```

```bash
docker compose up --no-build --detach --wait
```

### Upgrading from Phase 1

`git pull` then `make up` is enough: the `migrate` job adds the Phase 2 tables to your
existing database before any service starts, and keeps your Phase 1 accounts. (Phase 1
accounts get a ledger account the first time money moves through them.) `make up` also
removes the old `account-migrate` container, which the `migrate` job replaces.
`make clean && make up` starts from an empty database instead.

### Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `make venv`: `Python >= 3.11 is required` | The `python3` on your PATH is too old. Activate a newer environment (`conda create -n dfps python=3.13 -y && conda activate dfps`) or run `PYTHON=python3.12 make venv`. |
| `make verify` / `make test`: `no virtual environment at .venv` | Run `make venv` first. |
| `make up`: `address already in use` or `port is already allocated` | Something on your machine already uses that host port. Set the matching variable in `.env` (`POSTGRES_PORT`, `REDIS_PORT` or `GATEWAY_PORT`) to a free port and run `make up` again. A `.env` created before the 15432/16379 defaults may still say `5432`/`6379`; update those lines, or delete `.env` and run `make env`. |
| `make up`: `migrate` exits with an error | `docker compose logs migrate` shows which service's migration failed and why. `password authentication failed` means the volume was created with a different `POSTGRES_PASSWORD` than `.env` now has: restore the old password, or `make clean`. |
| A service stays `unhealthy` | `make ps` shows which one; `docker compose logs <service>` shows why. `curl -s localhost:8000/health/system` names the failing dependency. |
| A payment stays `PENDING` | An outbox relay or a consumer is not running. `/health/system` reports each service's `outbox` lag and `consumer:<stream>` checks; then `docker compose logs ledger-service payment-service`. |
| Start over from an empty database | `make clean` (deletes the volumes), then `make up`. |

---

## How a transfer works

```
client --POST /v1/transfers + Idempotency-Key--> gateway --> payment-service
  1. key seen before?            same body -> 200, Idempotent-Replayed: true; else 422
  2. GET account-service         both accounts exist (else 422), ACTIVE, same currency
                                 (else DECLINED immediately: 201)
  3. ONE database transaction:   payment (PENDING) + status history + outbox payment.created
  4. 202 Accepted, Location: /v1/payments/{id}

outbox relay --XADD--> dfps.payments --> ledger-service
  5. ONE database transaction:   record event_id (a redelivery stops here)
                                 lock A and B (SELECT ... FOR UPDATE, ascending id)
                                 balance >= amount ?  POSTED: DEBIT A + CREDIT B
                                                      REJECTED: no postings
                                 + outbox ledger.transaction.posted | rejected

outbox relay --XADD--> dfps.ledger --> payment-service
  6. ONE database transaction:   PENDING -> COMPLETED | DECLINED + history
                                 + outbox payment.completed | payment.declined

outbox relay --XADD--> dfps.payments --> notification-service
  7. "You sent ₩100,000 ..." to A, "You received ₩100,000 ..." to B
```

Each step either commits completely or not at all, so a crash between any two steps is
safe:

| Crash | What happens |
|---|---|
| After step 3 commits, before the event is published | The outbox row is still unpublished; the relay publishes it after restart. |
| In the middle of step 5 | PostgreSQL rolls back: no postings, no event. The message was never acknowledged, so Redis redelivers it (`XAUTOCLAIM`) and it is applied once. |
| After step 5 commits, before the acknowledgement | Redelivered; `processed_events` already has its `event_id`, so it is skipped. A unique index on `payment_id` is a second guard: a payment is decided once. |
| After `XADD`, before the outbox row is marked published | The event is published twice; every consumer deduplicates on `event_id`. |

---

## API

| Method | Path (via gateway) | Description |
|---|---|---|
| GET | `/health/live` | Process is alive (never checks dependencies) |
| GET | `/health/ready` | Gateway's own dependencies (Redis); 503 if any is down |
| GET | `/health/system` | Every service's readiness, in one response; 503 unless all ok |
| POST | `/v1/accounts` | Create an account: `{"owner_name": "...", "currency": "KRW"}`, returns 201 |
| GET | `/v1/accounts/{id}` | Fetch an account |
| GET | `/v1/accounts?limit=&offset=` | List accounts |
| PATCH | `/v1/accounts/{id}` | `{"status": "FROZEN"}` or `{"status": "ACTIVE"}`; a frozen account can neither send nor receive |
| POST | `/v1/deposits` | `{"account_id", "amount", "currency"}` + `Idempotency-Key`; money entering the system |
| POST | `/v1/transfers` | `{"source_account_id", "destination_account_id", "amount", "currency", "description"?}` + `Idempotency-Key` |
| GET | `/v1/payments/{id}` | A payment with its status history |
| GET | `/v1/payments?account_id=&status=&kind=&limit=&offset=` | List payments, newest first |
| GET | `/v1/balances/{account_id}` | Current balance, derived from the ledger, with the posting it comes from |
| GET | `/v1/ledger/accounts/{account_id}/postings?limit=&offset=` | Statement: postings, newest first, with `balance_after` |
| GET | `/v1/ledger/transactions/{id}` | A ledger transaction and its postings |
| GET | `/v1/ledger/trial-balance` | Debits = credits per currency, and every running balance re-checked |
| GET | `/v1/notifications?account_id=&payment_id=&limit=&offset=` | Messages sent to account holders |
| POST | `/v1/diagnostics/events` | Publish a test event (dev only, `DIAGNOSTICS_ENABLED=true`) |
| GET | `/v1/diagnostics/events/{id}` | Which consumer groups processed it |

Amounts are integers in the currency's minor unit (KRW has none, so `100000` is
₩100,000; `1234` USD is $12.34), strictly positive, at most 10^15. Strings and decimals
are rejected.

`POST /v1/transfers` and `POST /v1/deposits` answer:

| Code | Meaning |
|---|---|
| 202 Accepted | Payment created as `PENDING`; follow `Location: /v1/payments/{id}` until `COMPLETED` or `DECLINED` |
| 201 Created | Decided at intake: `DECLINED` with `ACCOUNT_NOT_ACTIVE` or `CURRENCY_MISMATCH`; no money moved |
| 200 OK | The same `Idempotency-Key` and body as an earlier request: the original payment, `Idempotent-Replayed: true` |
| 400 | `Idempotency-Key` missing, blank or longer than 255 characters |
| 422 | Invalid body, unknown account, or the key was already used with a different body |
| 503 | `account-service` unreachable; safe to retry with the same key |

`INSUFFICIENT_FUNDS` is decided by the ledger, under lock, so it arrives asynchronously
(202, then `DECLINED`). Errors use FastAPI's `{"detail": ...}` shape. A dependency outage
returns **503 + `Retry-After`** (transient, safe to retry); a bug returns 500. Neither
exposes internals, and every response carries an `X-Request-ID`, which also travels
through every event as its `correlation_id`.

---

## Design decisions

### Phase 2: moving money

| Decision | Why |
|---|---|
| **Ledger-centric balances**: no balance column anywhere; a balance is the newest posting's `balance_after` | One writer (the ledger) and one source of truth. Every balance comes with the postings that explain it, and the trial balance re-checks every running balance. |
| **Double entry enforced by PostgreSQL**, not only by Python | Triggers make `transactions` and `postings` append-only (`UPDATE`, `DELETE` and `TRUNCATE` raise). A deferred constraint trigger refuses, at `COMMIT`, any transaction whose debits and credits differ. `POSTED` needs at least two postings; `REJECTED` has none. A bug in application code cannot create or destroy money. |
| **Funds checked only in the ledger, under row locks** | `SELECT ... FOR UPDATE` on both accounts serializes payments that touch the same account, so concurrent transfers cannot overdraw (tested: 20 simultaneous debits of ₩100,000 from ₩1,000,000 post exactly 10). A balance read anywhere else would be stale by the time money moves. |
| **Locks always in ascending account-id order** | A->B and B->A wait for the same first lock instead of each holding what the other needs: no deadlocks (tested with opposing transfers at the same instant). |
| **Deposits debit a system funding account** | Every credit needs a debit. Money entering the system is debited from a per-currency `SYSTEM` account, which may go negative (it mirrors money held outside), so debits always equal credits. |
| **`Idempotency-Key` required on every POST that moves money** | The key is `UNIQUE`, stored with a SHA-256 fingerprint of the request. A retry replays the original response; a reused key with a different body is refused (422); concurrent duplicates race on the unique index and the losers replay. |
| **Transactional outbox** | Events are rows committed in the same transaction as the change they describe. A relay publishes them (`FOR UPDATE SKIP LOCKED`, one pipelined `XADD` per batch). There is no "committed but never announced" or "announced but rolled back". |
| **Inbox deduplication** | Each consumer records `event_id` in `processed_events` in the same transaction as its effect, so at-least-once delivery has exactly-once effects. |
| **Payment state machine** | `PENDING -> COMPLETED | DECLINED`; terminal states never change; every transition is a row in `payment_status_changes`. An illegal transition raises instead of overwriting. |
| **Cheap checks at intake, money decisions in the ledger** | Unknown accounts, frozen accounts and currency mismatches are caught synchronously (account-service over HTTP) before a payment exists. Only the ledger decides whether money is there. |
| **Event contracts as frozen Pydantic models** (`shared/events/contracts.py`) | Producers and consumers share one definition. A malformed payload is a permanent error and goes to the dead-letter stream instead of being retried forever. |
| **One `migrate` job for every service** | It runs each service's own Alembic history (each owns its schema) before any service starts. |

### Phase 1: foundation

These choices prepare for the core financial-systems problem. Picture the application
crashing after debiting Account A but before crediting Account B.

| Decision | Why |
|---|---|
| **Schema-per-service** in one Postgres cluster; each pool pins `search_path` | Clear data ownership now; a service can move to its own database later without code changes. `/health/ready` fails if the schema is missing. |
| **Money as integers in minor units** (`shared/schemas/money.py`) | Floats cannot represent ₩0.1 or $0.10 exactly. KRW has 0 decimals, USD has 2. |
| **No `balance` column** | Balances are derived from double-entry ledger postings. A balance that any code path can `UPDATE` is how money disappears. Clients can never send a balance (`extra="forbid"`). |
| **Liveness vs readiness** | A Postgres outage marks services *not ready*, so traffic stops, but they don't restart-loop. Recovery is automatic (`pool_pre_ping`, consumer reconnect). |
| **Redis Streams consumer groups, at-least-once** | One group per service: every service sees every event; instances of a service share the work. XACK only after success; `XAUTOCLAIM` re-delivers messages from failed handlers or crashed instances; unparseable messages go to `<stream>.dead-letter`. |
| **Idempotent consumers** | At-least-once means duplicates. Handlers deduplicate on `event_id`. |
| **Redis `appendonly yes` + `noeviction`** | The broker must not silently drop financial events under memory pressure. |
| **Migrations as a one-shot Compose job** | `migrate` runs Alembic (with a Postgres advisory lock per schema) before the services start; app replicas never race on DDL. |
| **`statement_timeout` on every connection** | A slow query cannot hold row locks indefinitely. |
| **Structured JSON logs + `X-Request-ID`** | One request can be traced through gateway -> service -> event consumers. |

---

## Project layout

```
.
├── services/
│   ├── api_gateway/            reverse proxy + /health/system
│   ├── account_service/        accounts API, freeze/unfreeze, account.opened via outbox
│   ├── payment_service/        transfers/deposits, idempotency, intake, state machine
│   ├── ledger_service/         double-entry book, balances, statements, trial balance
│   ├── risk_service/           event consumer (fraud detection in Phase 3)
│   ├── settlement_service/
│   └── notification_service/   messages to both parties of a payment
│   (each service with a database: app/models.py + migrations/ with its own Alembic history)
├── shared/
│   ├── schemas/                health contracts, currency rules, Amount type
│   ├── events/                 envelope, contracts, outbox relay, Redis Streams consumer
│   └── utilities/              config, database, redis, logging, health, app factory, migrations
├── infrastructure/
│   ├── docker/                 one Dockerfile for every Python service
│   ├── postgres/init/          creates one schema per service
│   └── redis/                  durable broker configuration
├── frontend/dashboard/         React + TypeScript (later phase)
├── tests/
│   ├── unit/                   no infrastructure needed
│   ├── integration/            run against the live stack
│   └── load/                   async load generator
├── scripts/                    setup_venv.sh, verify_infrastructure.py, demo_transfer.py
├── docker-compose.yml
├── .env.example
├── requirements.txt            runtime (pinned)
└── requirements-dev.txt        + pytest, ruff
```

Each service is created with `shared.utilities.app_factory.create_service_app`, so all of
them get the same logging, request IDs, error handling, health endpoints, connection
lifecycle, outbox relay and event consumers.

---

## Testing

```bash
make test-unit          # 108 tests, no Docker required
make up                 # then:
make test-integration   # 28 tests against the live stack
make verify             # end-to-end infrastructure check (8 checks)
make demo               # the brief's example, with safety checks
make load               # small load test through the gateway
make lint
```

What the integration suite proves:

- **The brief's example**: A ₩1,000,000 -> ₩900,000 and B ₩200,000 -> ₩300,000, both
  postings in one balanced ledger transaction, both parties notified.
- **Declines move no money**: insufficient funds, currency mismatch, frozen accounts,
  unknown accounts.
- **Idempotency**: a retry returns the same payment; 8 concurrent requests with one key
  create one payment; a key reused for a different request is refused.
- **Concurrency**: 10 simultaneous ₩300,000 transfers from ₩1,000,000 complete exactly 3;
  20 simultaneous ledger debits post exactly 10; opposing transfers never deadlock.
- **The database itself refuses** to update or delete postings, rewrite a decided
  transaction, commit an unbalanced transaction, or decide a payment twice.
- **The event bus**: per-group fan-out, retry after a handler failure, takeover of a
  crashed instance's message, and dead-lettering.

Integration tests skip themselves when the stack is not running. CI runs lint, the unit
tests, then the whole stack with `verify`, the integration tests and the demo.

---

## Roadmap

**Phase 3: risk and fraud detection (machine learning).** `risk-service` scores every
payment before the ledger posts it, adding `PENDING -> AUTHORIZED` and a `RISK` decline
reason to the state machine:

- Rules first: amount limits, velocity (payments per account per minute), new accounts,
  new counterparties.
- Then a PyTorch model trained on synthetic transaction data, with features computed
  from the ledger (amount relative to the account's history, velocity, time of day,
  counterparty novelty). It is served inside the service under a latency budget, and
  every decision is stored with its score and the features that drove it.
- Offline evaluation (precision/recall at a fixed false-positive rate) and a shadow mode
  that scores without declining, before the model is allowed to block payments.

**Later phases:** refunds (as reversing ledger transactions, never edits), settlement
batches and reconciliation against the ledger, signed (HMAC) webhooks, JWT auth and rate
limiting at the gateway, Prometheus + Grafana, and the React dashboard.
