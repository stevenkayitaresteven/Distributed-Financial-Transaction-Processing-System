# Distributed Financial Transaction Processing System

Distributed systems. API communication. Cryptographic authentication. Transaction state
management. Fraud detection using machine learning. Financial settlement. Fault tolerance.
Event-driven architecture.

An event-driven, microservice platform that moves money safely. You can create accounts,
initiate payments and transfers, authorize or decline them, process them asynchronously,
maintain balances, detect fraud, refund, record every operation in a double-entry ledger,
and reconcile against settlement records.

> **Status: Phase 3 (operations dashboard and risk engine).** Money moves end to end
> (Phase 2): idempotent intake, a double-entry ledger that is the only source of balances,
> a transactional outbox to Redis Streams, and notifications to both parties. Phase 3 adds
> a banking operations dashboard (React + TypeScript, updated live over a WebSocket) and
> `rules-v1`, an explainable risk engine that scores every payment in shadow mode. Next: a
> PyTorch fraud model, measured against those rules before it may block a payment.

![The Overview page: customer balances, volume, outcomes, ledger integrity and risk alerts, updated live](docs/screenshots/overview.webp)

---

## Architecture

```
               OPERATIONS DASHBOARD              :3000  React + TypeScript, served by nginx
          REST /v1/*  +  WebSocket /v1/events/live (same origin, proxied)
                         |
                         v
                    API GATEWAY                  :8000  (the only entry point to the services)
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
| `dashboard` | 3000 | n/a | Operations console: nginx serves the app and proxies `/v1` and the WebSocket to the gateway |
| `api-gateway` | 8000 | n/a | Routes `/v1/*`; system health; event log and live WebSocket feed; request metrics, stream and availability reports |
| `account-service` | 8001 | `accounts` | Accounts and their status; publishes `account.opened` |
| `payment-service` | 8002 | `payments` | Transfers and deposits: idempotency keys, intake checks, payment state machine |
| `ledger-service` | 8003 | `ledger` | Double-entry journal; authorizes funds; the only source of balances |
| `risk-service` | 8004 | `risk` | Scores every payment (`rules-v1`, shadow mode), stores the reasons and features; publishes `risk.assessed` |
| `settlement-service` | 8005 | `settlement` | Settlement and reconciliation (later phase) |
| `notification-service` | 8006 | `notifications` | Tells both parties what happened; publishes `notification.sent` (webhooks later) |

Every Python service serves interactive API docs at `http://localhost:<port>/docs`.

### Technology

| Layer | Technology | Purpose |
|---|---|---|
| Backend | Python 3.13 + FastAPI | Financial APIs |
| Database | PostgreSQL 16 | Persistent financial records |
| Message broker | Redis 7 Streams | Asynchronous communication |
| ORM / migrations | SQLAlchemy 2 (async, asyncpg) + Alembic | Database operations |
| Validation | Pydantic 2 + pydantic-settings | Data and config validation |
| Containerization | Docker + Compose | Service deployment |
| Frontend | React 19 + TypeScript, Vite, Tailwind CSS 4 | Operations dashboard |
| Frontend data | TanStack Query, Recharts, Lucide icons | Server state and live invalidation, charts, icons |
| Web server | nginx (unprivileged image) | Serves the dashboard; proxies the API and the WebSocket |
| Testing | Pytest, Vitest, Playwright | Backend, frontend unit and browser end-to-end tests |
| Later phases | PyTorch, JWT, Prometheus + Grafana | Fraud model, auth, monitoring |

---

## Quick start

Prerequisites: Docker with Compose v2, `make`, and Python 3.11+ for the local tooling
(the services themselves run Python 3.13 inside Docker, and the dashboard is built inside
Docker too; Node 22+ is only needed to work on the dashboard with hot reload). With conda you can use any
environment on 3.11 or newer; `PYTHON=python3.13 make venv` picks a specific interpreter.

```bash
make venv                       # 1. create .venv and install pinned dependencies
make env                        # 2. create .env from .env.example (optional; defaults work)
make up                         # 3. build images, migrate, start everything, wait until healthy
make verify                     # 4. prove every component communicates correctly
make demo                       # 5. the brief's example: transfer ₩100,000 from A to B
make seed                       # 6. demo accounts and payments for the dashboard
```

Then open the dashboard at **http://localhost:3000** (the API docs are at
http://localhost:8000/docs).

`make verify` output:

```
  PASS  Gateway liveness api-gateway v0.1.0
        ok   account-service        postgres=ok (2.56ms), redis=ok (2.03ms), outbox=ok (2.11ms)
        ok   payment-service        postgres=ok (6.08ms), redis=ok (5.41ms), consumer:dfps.ledger=ok, outbox=ok (5.77ms)
        ok   ledger-service         postgres=ok (2.44ms), redis=ok (1.8ms), consumer:dfps.payments=ok, consumer:dfps.accounts=ok, consumer:dfps.diagnostics=ok, outbox=ok (2.12ms)
        ok   risk-service           postgres=ok (10.07ms), redis=ok (8.67ms), consumer:dfps.payments=ok, consumer:dfps.diagnostics=ok, outbox=ok (9.78ms)
        ok   settlement-service     postgres=ok (1.45ms), redis=ok (1.65ms)
        ok   notification-service   postgres=ok (4.31ms), redis=ok (3.14ms), consumer:dfps.payments=ok, consumer:dfps.diagnostics=ok
  PASS  System health (gateway -> services -> Postgres/Redis) 6 services + gateway healthy
  PASS  Schema-per-service isolation + Redis durability 6 schemas isolated; Redis 7.4.12 with AOF on
  PASS  PostgreSQL write/read via gateway account 2d4b... written and read back
  PASS  Request ID propagation X-Request-ID echoed through gateway -> account-service
  PASS  Input validation and routing errors 422 on bad currency, 404 on unknown account and route
  PASS  Redis Streams fan-out (payment -> 3 consumers) consumed by all groups (~0.7ms each)
  PASS  Payment flow (outbox -> ledger -> payment -> notification) deposit + transfer completed in 156ms; 2 notified; books balance
  PASS  Risk engine scores the payment (shadow mode) rules-v1: score 0.00 (LOW), recommendation: No action
  PASS  Dashboard (nginx -> gateway, same-origin WebSocket) app shell + API + live WebSocket via http://localhost:3000

10/10 checks passed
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

`make seed` opens 14 accounts (12 in KRW, 2 in USD, invented names), funds them, and sends
ordinary transfers, a few that the risk engine flags (large amounts to new recipients, a
burst of payouts, an amount far above an account's habit) and three that are declined:

```
  ✓ Opened            12 KRW and 2 USD accounts
  ✓ Funded            one deposit each
  ✓ Ordinary traffic  19 KRW and 6 USD transfers
  ✓ Risk signals      large amounts, a burst, an amount spike
  ✓ Declines          2 insufficient funds, 1 frozen recipient

54 completed, 3 declined in 4.0s. Open the dashboard: http://localhost:3000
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

### Upgrading from Phase 2

`git pull` then `make up`. Compose builds the new `dashboard` image, and the `migrate` job
creates the risk-service tables before any service starts; existing accounts, payments
and ledger history are kept. Payments made before the upgrade have no risk score. Run
`make seed` for fresh activity, or `make clean && make up` to start from an empty database.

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
| `make up`: `address already in use` or `port is already allocated` | Something on your machine already uses that host port. Set the matching variable in `.env` (`POSTGRES_PORT`, `REDIS_PORT`, `GATEWAY_PORT` or `DASHBOARD_PORT`) to a free port and run `make up` again. A `.env` created before the 15432/16379 defaults may still say `5432`/`6379`; update those lines, or delete `.env` and run `make env`. |
| `make up`: `migrate` exits with an error | `docker compose logs migrate` shows which service's migration failed and why. `password authentication failed` means the volume was created with a different `POSTGRES_PASSWORD` than `.env` now has: restore the old password, or `make clean`. |
| A service stays `unhealthy` | `make ps` shows which one; `docker compose logs <service>` shows why. `curl -s localhost:8000/health/system` names the failing dependency. |
| A payment stays `PENDING` | An outbox relay or a consumer is not running. `/health/system` reports each service's `outbox` lag and `consumer:<stream>` checks; then `docker compose logs ledger-service payment-service`. |
| Dashboard: the top bar says `Live feed reconnecting` | The WebSocket to the gateway dropped; it retries with backoff (1 s up to 15 s) and pages poll in the meantime. `make ps` shows whether `api-gateway` is healthy. |
| Dashboard pages are empty | The database is new: run `make seed`, or send a payment from the Payments page. |
| Start over from an empty database | `make clean` (deletes the volumes), then `make up`. |

## Dashboard

An operations console in the spirit of a bank's transaction-monitoring screen: dark navy,
one electric blue accent, and green, amber and red reserved for status. It reads
everything through the API gateway, and a WebSocket pushes every event as it lands on the
bus, so balances, payments, risk alerts and the event log change on screen within
milliseconds of the money moving.

| | |
|---|---|
| ![Transfers: a quick transfer form, median time per pipeline stage, and a live tracker of every payment's stages](docs/screenshots/transfers.webp) | ![Risk Engine: score distribution, rule hits, outcome by risk level, and alerts](docs/screenshots/risk.webp) |
| **Transfers.** Send one, then watch its five stages light up | **Risk Engine.** Every score, why it fired, and what to do |
| ![Payment detail: amount, route, the journey across services, status history, risk reasons and notifications](docs/screenshots/payment.webp) | ![Ledger: the journal with debit and credit columns and the trial balance](docs/screenshots/ledger.webp) |
| **Payment detail.** One payment across every service | **Ledger.** Σ Debit = Σ Credit, re-checked live |
| ![Infrastructure: health of every service, PostgreSQL and Redis, gateway traffic and the Redis Streams](docs/screenshots/infrastructure.webp) | ![Event Logs: every event on the bus, filterable, with each request's journey by correlation ID](docs/screenshots/events.webp) |
| **Infrastructure.** Health, traffic, latency, streams | **Event Logs.** The bus, newest first, searchable |

| Section | Page | What it shows |
|---|---|---|
| Overview | **Overview** | Total customer balance, volume, successful, failed and pending payments, volume over time, ledger integrity, risk alerts, recent activity, infrastructure status |
| | **Accounts** | Accounts with their status and ledger balance; search, open, freeze and unfreeze. An account's page has its statement, payments, risk scores and notifications |
| Transactions | **Payments** | New transfer or deposit (sent with a fresh idempotency key), and every payment, filterable. A payment's page shows its journey across the services, status history, ledger postings, risk assessment and the messages sent |
| | **Transfers** | Quick transfer, the median time from creation to each stage, and a live tracker of each payment's stages: created, risk scored, ledger, settled, notified |
| | **Ledger** | The journal with debit and credit columns, every ledger balance, and the trial balance: Σ Debit = Σ Credit per currency |
| Analytics | **Risk Engine** | Assessments per score band, rule hits, outcome by level, and alerts with each rule's reason and a recommendation (`Flag for manual review` for high risk) |
| | **Analytics** | Outcomes over time, completed value, settlement latency percentiles, amount distribution, mix of transfers and deposits, most active accounts |
| | **Reports** | Daily and monthly volume, outcome ratios, settlement latency, and the reconciliation of completed payments against posted ledger transactions; every table exports to CSV |
| System | **Infrastructure** | Health and an hour of availability for the gateway, six services, PostgreSQL and Redis; requests, errors and p95 latency per service; each Redis stream with its consumer groups' lag and pending messages |
| | **Event Logs** | Every event on the bus, newest first, filtered by stream, type, payment, account or correlation ID |
| | **Settings** | Live updates on or off, the fallback refresh interval and the default currency; kept in this browser only |

The top bar searches owners, account IDs and payment IDs (press `/`), and shows whether
the live feed is connected and whether every component is healthy.

**Live updates.** The gateway runs one `XREAD` loop over the business streams and pushes
each new event to every open dashboard (`WS /v1/events/live`). The dashboard does not
patch its state from those messages: each event marks the cached queries it makes stale
(a `payment.completed` refreshes that payment, the payment lists, balances and
statistics), and TanStack Query refetches them through the REST API, coalescing bursts.
The REST API stays the only source of what a page shows, and a reconnect needs no resync.
While the socket is down, pages poll at the fallback interval; it reconnects with
exponential backoff.

**Production container.** `frontend/dashboard/Dockerfile` builds the app with Node 22
and serves it from an unprivileged nginx (port 8080 in the container, published on
`127.0.0.1:3000`). nginx proxies `/v1`, `/health` and the WebSocket upgrade to the
gateway, so the browser talks to one origin: no CORS, and a strict Content Security
Policy (`connect-src 'self'`, no inline scripts). Hashed assets are cached for a year;
`index.html` never is. Source maps are left out of the image.

**Working on the dashboard** (Node 22+), against the running stack:

```bash
make dashboard-install          # npm ci
make dashboard-dev              # Vite with hot reload on http://localhost:5173, proxied to the gateway
make dashboard-check            # typecheck, unit tests (Vitest) and a production build
```

```bash
make e2e-install                # once: the browser the end-to-end tests drive
make e2e                        # Playwright against http://localhost:3000
```

See [frontend/dashboard/README.md](frontend/dashboard/README.md) for the code layout.

## Risk engine

`risk-service` consumes every `payment.created`, in its own consumer group and in
parallel with the ledger, and scores it with `rules-v1`: transparent rules, each adding a
weight `w` when it fires. Weights combine like independent probabilities,
`score = 1 - (1 - w1)(1 - w2)...`, so one strong signal scores high, weak ones add up, and
the score never exceeds 1.

| Rule | Fires when | Weight |
|---|---|---:|
| `LARGE_AMOUNT` | The amount is at least ₩5,000,000, ¥500,000, $5,000 or €5,000 | 0.6 |
| `AMOUNT_SPIKE` | At least 5 times the account's median payment, once it has 3 earlier payments | 0.5 |
| `HIGH_VELOCITY` | 5 or more payments from the account in 60 seconds (0.6 from 10) | 0.4 |
| `NEW_COUNTERPARTY_LARGE` | The first payment to this recipient, and at least 20% of "large" | 0.3 |

| Level | Score | Recommendation |
|---|---|---|
| High | 0.7 and above | Flag for manual review |
| Medium | 0.4 to 0.7 | Monitor the account |
| Low | below 0.4 | No action |

Each assessment is stored with its score, level, the reason for every rule that fired
(for example *Unusual transaction amount: ₩6,200,000 is at or above the ₩5,000,000
review threshold*) and the exact features the rules read, then published as
`risk.assessed`. **Shadow mode:** the score never blocks a payment. The Risk Engine page
compares each level with how the payments actually ended, and those stored features are
the training set for the PyTorch model that comes next.

---

## How a transfer works

```
client --POST /v1/transfers + Idempotency-Key--> gateway --> payment-service
  1. key seen before?            same body -> 200, Idempotent-Replayed: true; else 422
  2. GET account-service         both accounts exist (else 422), ACTIVE, same currency
                                 (else DECLINED immediately: 201)
  3. ONE database transaction:   payment (PENDING) + status history + outbox payment.created
  4. 202 Accepted, Location: /v1/payments/{id}

outbox relay --XADD--> dfps.payments --> risk-service      (in parallel, shadow mode)
     score with rules-v1, store reasons + features, outbox risk.assessed; never blocks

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
                                 + outbox notification.sent, one per message
```

The dashboard's Transfers page draws exactly these steps for every payment as their
events arrive, and a payment's detail page lists them with the time since creation.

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
| GET | `/v1/accounts?q=&status=&currency=&newest_first=&limit=&offset=` | List accounts; `q` matches the owner name or an ID prefix |
| PATCH | `/v1/accounts/{id}` | `{"status": "FROZEN"}` or `{"status": "ACTIVE"}`; a frozen account can neither send nor receive |
| POST | `/v1/deposits` | `{"account_id", "amount", "currency"}` + `Idempotency-Key`; money entering the system |
| POST | `/v1/transfers` | `{"source_account_id", "destination_account_id", "amount", "currency", "description"?}` + `Idempotency-Key` |
| GET | `/v1/payments/{id}` | A payment with its status history |
| GET | `/v1/payments?account_id=&status=&kind=&limit=&offset=` | List payments, newest first |
| GET | `/v1/payments/stats?window_hours=&bucket=` | Totals, volume per `minute`/`hour`/`day`, latency percentiles, decline reasons, amount distribution, most active accounts |
| GET | `/v1/balances/{account_id}` | Current balance, derived from the ledger, with the posting it comes from |
| GET | `/v1/balances?account_id=&kind=&currency=&limit=&offset=` | Many balances at once (repeat `account_id`); `kind=CUSTOMER` or `SYSTEM` |
| GET | `/v1/ledger/accounts/{account_id}/postings?limit=&offset=` | Statement: postings, newest first, with `balance_after` |
| GET | `/v1/ledger/transactions?account_id=&payment_id=&status=&kind=&limit=&offset=` | The journal: transactions with their postings, newest first |
| GET | `/v1/ledger/transactions/{id}` | A ledger transaction and its postings |
| GET | `/v1/ledger/summary` | Decided transactions per currency, kind and status: what reconciliation compares payments against |
| GET | `/v1/ledger/trial-balance` | Debits = credits per currency, and every running balance re-checked |
| GET | `/v1/notifications?account_id=&payment_id=&limit=&offset=` | Messages sent to account holders |
| GET | `/v1/risk/assessments?level=&min_score=&account_id=&limit=&offset=` | Risk assessments, newest first |
| GET | `/v1/risk/assessments/{payment_id}` | One payment's score, level, reasons, recommendation and features |
| GET | `/v1/risk/rules` | The active rules: code, weight, the payment kinds each applies to, and a description |
| GET | `/v1/risk/summary?window_hours=` | Assessments per level, score histogram, rule hits, outcome by level, model version |
| GET | `/v1/events?stream=&event_type=&correlation_id=&payment_id=&account_id=&before=&limit=` | Events on the bus, newest first; `before` is the cursor for the next page |
| WS | `/v1/events/live` | `hello`, then one `event` message per new event, and a `heartbeat` every 20 s |
| GET | `/v1/system/metrics` | Requests, errors and latency per service, in 10-second buckets over 15 minutes |
| GET | `/v1/system/streams` | Every Redis stream with its length and each consumer group's lag and pending count |
| GET | `/v1/system/availability` | An hour of health probes (every 10 s) for every service, PostgreSQL and Redis |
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

### Phase 3: watching money move

| Decision | Why |
|---|---|
| **Shadow mode first**: the risk engine scores every payment and blocks none | A model that can decline payments must first prove itself on real traffic. Score, reasons and recommendation are stored beside the real outcome, and the Risk Engine page's outcome-by-level table is the running evaluation. |
| **Explainable rules as the baseline** (`rules-v1`) | Each hit carries a sentence an analyst can act on. The rules are the bar the PyTorch model has to clear, and every assessment stores the features the rules read, so the model trains on exactly what they saw. |
| **Risk scores in parallel with the ledger** | Its own consumer group on `dfps.payments` adds no latency to settlement. When scores start to decide, risk moves in front of the ledger (`PENDING -> AUTHORIZED`). |
| **The dashboard reaches only the gateway, from one origin** | nginx serves the app and proxies the API and the WebSocket, so there is no CORS, the CSP allows `connect-src 'self'` only, and the services stay unreachable from the browser. |
| **Live updates invalidate, they do not patch** | The WebSocket says what changed; the page refetches it through REST. One source of truth for what is displayed, no drift between pushed and fetched state, and nothing to resynchronise after a reconnect. |
| **The event log reads Redis Streams directly** | The bus already keeps every event with its correlation ID. `XREVRANGE` across the streams gives a cursor-paged log and any payment's journey with no extra store, and the gateway reads outside every consumer group, so it cannot disturb delivery. |
| **Operational views kept in gateway memory** | Request metrics (10-second buckets, 15 minutes) and health history (10-second probes, one hour) cover one gateway process; Prometheus and Grafana replace them when there is more than one. |
| **Seeded demo data goes through the public API** | `make seed` sends deposits and transfers exactly as a client would, so every row the dashboard shows was scored, posted, settled and notified by the real services. |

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
│   ├── api_gateway/            reverse proxy, /health/system, event log + WebSocket, ops reports
│   ├── account_service/        accounts API, freeze/unfreeze, account.opened via outbox
│   ├── payment_service/        transfers/deposits, idempotency, intake, state machine
│   ├── ledger_service/         double-entry book, balances, statements, trial balance
│   ├── risk_service/           rules-v1 risk scoring in shadow mode, assessments API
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
├── frontend/dashboard/         operations dashboard: React + TypeScript, nginx image, Playwright e2e
├── docs/screenshots/           the images in this README
├── tests/
│   ├── unit/                   no infrastructure needed
│   ├── integration/            run against the live stack
│   └── load/                   async load generator
├── scripts/                    setup_venv.sh, verify_infrastructure.py, demo_transfer.py, seed_demo_data.py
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
make test-unit          # 146 tests, no Docker required
make dashboard-check    # dashboard: typecheck, 31 Vitest tests, production build
make up                 # then:
make test-integration   # 38 tests against the live stack
make verify             # end-to-end infrastructure check (10 checks)
make e2e                # 6 Playwright tests drive the dashboard in Chromium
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
- **What the dashboard reads**: one transfer's journey through every service under a
  single correlation ID, the event log's filters and cursor, the live WebSocket
  delivering `payment.created` and `payment.completed`, statistics counting the new
  payment, risk scores (`LARGE_AMOUNT` flags a ₩5,000,000 transfer, which still
  completes), and every operational report.

The browser tests send a transfer from the Transfers page and follow it to `Completed`
and a balanced ledger entry, see a transfer larger than the balance declined, and open
every page with no console errors.

Integration tests skip themselves when the stack is not running. CI runs lint and the
unit tests, checks and builds the dashboard, then starts the whole stack and runs
`verify`, the integration tests, the demo and the browser tests.

---

## Roadmap

**Next: a PyTorch fraud model.** Trained on the features every assessment already stores
(the amount, its ratio to the account's median payment, payment history, velocity and
counterparty novelty), new ones such as time of day, and synthetic labelled fraud. It is
served inside `risk-service` under a latency budget and runs in shadow mode beside
`rules-v1`, and the dashboard compares the two on the same payments (precision and recall
at a fixed false-positive rate) before either may block a payment. Then risk moves in
front of the ledger, adding `PENDING -> AUTHORIZED` and a `RISK` decline reason to the
state machine.

**Later phases:** refunds (as reversing ledger transactions, never edits), settlement
batches and reconciliation with external banks, signed (HMAC) webhooks, JWT auth and rate
limiting at the gateway (the dashboard's top bar already has a place for the signed-in
operator), and Prometheus + Grafana.
