# Distributed Financial Transaction Processing System

Distributed systems. API communication. Cryptographic authentication. Transaction state
management. Fraud detection using machine learning. Financial settlement. Fault tolerance.
Event-driven architecture.

An event-driven, microservice platform that moves money safely. You can create accounts,
initiate payments and transfers, authorize or decline them, process them asynchronously,
maintain balances, detect fraud, refund, record every operation in a double-entry ledger,
and reconcile against settlement records.

> **Status: Phase 1 complete (infrastructure foundation).** All seven services run in
> Docker Compose on PostgreSQL and Redis Streams, with health checks, migrations and a
> verification script. Money movement (Phase 2) is built on top of this foundation.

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
| `account-service` | 8001 | `accounts` | Financial accounts |
| `payment-service` | 8002 | `payments` | Payments and transfers (event producer) |
| `ledger-service` | 8003 | `ledger` | Double-entry journal (event consumer) |
| `risk-service` | 8004 | `risk` | Fraud detection (event consumer) |
| `settlement-service` | 8005 | `settlement` | Settlement and reconciliation |
| `notification-service` | 8006 | `notifications` | Webhooks (event consumer) |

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
make up                         # 3. build images, start everything, wait until healthy
make verify                     # 4. prove every component communicates correctly
```

`make verify` output:

```
  PASS  Gateway liveness api-gateway v0.1.0
        ok   account-service        postgres=ok (2.28ms), redis=ok (1.27ms)
        ok   payment-service        postgres=ok (4.46ms), redis=ok (1.79ms)
        ok   ledger-service         postgres=ok (2.42ms), redis=ok (1.11ms), consumer:dfps.diagnostics=ok
        ok   risk-service           postgres=ok (1.68ms), redis=ok (2.24ms), consumer:dfps.diagnostics=ok
        ok   settlement-service     postgres=ok (1.98ms), redis=ok (2.74ms)
        ok   notification-service   postgres=ok (2.97ms), redis=ok (1.74ms), consumer:dfps.diagnostics=ok
  PASS  System health (gateway -> services -> Postgres/Redis) 6 services + gateway healthy
  PASS  Schema-per-service isolation + Redis durability 6 schemas isolated; Redis 7.4 with AOF on
  PASS  PostgreSQL write/read via gateway account 41c5... written and read back
  PASS  Request ID propagation X-Request-ID echoed through gateway -> account-service
  PASS  Input validation and routing errors 422 on bad currency, 404 on unknown account and route
  PASS  Redis Streams fan-out (payment -> 3 consumers) consumed by all groups (~1ms each)

7/7 checks passed
```

Try it by hand:

```bash
curl -s localhost:8000/health/system | python -m json.tool
```

```bash
curl -s -X POST localhost:8000/v1/accounts -H 'content-type: application/json' \
     -d '{"owner_name": "Account A", "currency": "KRW"}'
```

Other targets: `make ps`, `make logs`, `make psql`, `make redis-cli`, `make down`,
`make clean` (also deletes volumes). Run `make help` for the list.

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

### Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `make venv`: `Python >= 3.11 is required` | The `python3` on your PATH is too old. Activate a newer environment (`conda create -n dfps python=3.13 -y && conda activate dfps`) or run `PYTHON=python3.12 make venv`. |
| `make verify` / `make test`: `no virtual environment at .venv` | Run `make venv` first. |
| `make up`: `address already in use` or `port is already allocated` | Something on your machine already uses that host port. Set the matching variable in `.env` (`POSTGRES_PORT`, `REDIS_PORT` or `GATEWAY_PORT`) to a free port and run `make up` again. A `.env` created before the 15432/16379 defaults may still say `5432`/`6379`; update those lines, or delete `.env` and run `make env`. |
| A service stays `unhealthy` | `make ps` shows which one; `docker compose logs <service>` shows why. `curl -s localhost:8000/health/system` names the failing dependency. |
| Start over from an empty database | `make clean` (deletes the volumes), then `make up`. |

---

## API (Phase 1)

| Method | Path (via gateway) | Description |
|---|---|---|
| GET | `/health/live` | Process is alive (never checks dependencies) |
| GET | `/health/ready` | Gateway's own dependencies (Redis); 503 if any is down |
| GET | `/health/system` | Every service's readiness, in one response; 503 unless all ok |
| POST | `/v1/accounts` | Create an account: `{"owner_name": "...", "currency": "KRW"}`, returns 201 |
| GET | `/v1/accounts/{id}` | Fetch an account |
| GET | `/v1/accounts?limit=&offset=` | List accounts |
| POST | `/v1/diagnostics/events` | Publish a test event (dev only, `DIAGNOSTICS_ENABLED=true`) |
| GET | `/v1/diagnostics/events/{id}` | Which consumer groups processed it |

Errors use FastAPI's `{"detail": ...}` shape. A dependency outage returns
**503 + `Retry-After`** (transient, safe to retry); a bug returns 500. Neither exposes
internals, and every response carries an `X-Request-ID`.

---

## Design decisions in Phase 1

These choices prepare for the core financial-systems problem. Picture the application
crashing after debiting Account A but before crediting Account B.

| Decision | Why |
|---|---|
| **Schema-per-service** in one Postgres cluster; each pool pins `search_path` | Clear data ownership now; a service can move to its own database later without code changes. `/health/ready` fails if the schema is missing. |
| **Money as integers in minor units** (`shared/schemas/money.py`) | Floats cannot represent ₩0.1 or $0.10 exactly. KRW has 0 decimals, USD has 2. |
| **No `balance` column yet** | In Phase 2 balances are derived from double-entry ledger postings. A balance that any code path can `UPDATE` is how money disappears. Clients can never send a balance (`extra="forbid"`). |
| **Liveness vs readiness** | A Postgres outage marks services *not ready*, so traffic stops, but they don't restart-loop. Recovery is automatic (`pool_pre_ping`, consumer reconnect). |
| **Redis Streams consumer groups, at-least-once** | One group per service: every service sees every event; instances of a service share the work. XACK only after success; `XAUTOCLAIM` re-delivers messages from failed handlers or crashed instances; unparseable messages go to `<stream>.dead-letter`. |
| **Idempotent consumers** | At-least-once means duplicates. Handlers deduplicate on `event_id` (the diagnostics consumer uses `HSETNX`). |
| **Redis `appendonly yes` + `noeviction`** | The broker must not silently drop financial events under memory pressure. |
| **Migrations as a one-shot Compose job** | `account-migrate` runs Alembic (with a Postgres advisory lock) before `account-service` starts; app replicas never race on DDL. |
| **`statement_timeout` on every connection** | A slow query cannot hold row locks indefinitely. |
| **Structured JSON logs + `X-Request-ID`** | One request can be traced through gateway -> service -> event consumers. |

---

## Project layout

```
.
├── services/
│   ├── api_gateway/            reverse proxy + /health/system
│   ├── account_service/        accounts API, SQLAlchemy model, Alembic migrations
│   ├── payment_service/        event producer (diagnostics now; transfers next)
│   ├── ledger_service/         event consumer
│   ├── risk_service/           event consumer
│   ├── settlement_service/
│   └── notification_service/   event consumer
├── shared/
│   ├── schemas/                health contracts, currency rules
│   ├── events/                 envelope, Redis Streams publisher/consumer, stream names
│   └── utilities/              config, database, redis, logging, health, app factory
├── infrastructure/
│   ├── docker/                 one Dockerfile for every Python service
│   ├── postgres/init/          creates one schema per service
│   └── redis/                  durable broker configuration
├── frontend/dashboard/         React + TypeScript (later phase)
├── tests/
│   ├── unit/                   no infrastructure needed
│   ├── integration/            run against the live stack
│   └── load/                   async load generator
├── scripts/                    setup_venv.sh, verify_infrastructure.py
├── docker-compose.yml
├── .env.example
├── requirements.txt            runtime (pinned)
└── requirements-dev.txt        + pytest, ruff
```

Each service is created with `shared.utilities.app_factory.create_service_app`, so all of
them get the same logging, request IDs, error handling, health endpoints, connection
lifecycle and event consumers.

---

## Testing

```bash
make test-unit          # 46 tests, no Docker required
make up                 # then:
make test-integration   # 9 tests against the live stack
make verify             # end-to-end infrastructure check
make load               # small load test through the gateway
make lint
```

The integration suite includes real-Redis tests of the consumer: per-group fan-out, retry
after a handler failure, takeover of a crashed instance's message, and dead-lettering.
Integration tests skip themselves when the stack is not running.

---

## Roadmap

**Phase 2: move money safely.** The reference scenario:

| Account | Before | After transfer of ₩100,000 |
|---|---:|---:|
| A | ₩1,000,000 | ₩900,000 |
| B | ₩200,000 | ₩300,000 |

The transfer must verify that A exists, check funds, authorize, debit A, credit B, record
both entries, notify, and return the result, and it must stay correct if the process
crashes between any two of those steps. The building blocks:

- **Atomic database transactions** with row locks in a consistent order (no deadlocks)
- **Double-entry ledger**: every posting's entries sum to zero; balances are derived
- **Idempotency keys** (`Idempotency-Key` header): a retried request cannot pay twice
- **Transaction state machine**: `PENDING -> AUTHORIZED -> COMPLETED | DECLINED | FAILED`
- **Transactional outbox**: the event row is committed with the business change, then relayed to Redis Streams
- **Event deduplication** in consumers, keyed by `event_id`

**Later phases:** risk rules and a PyTorch fraud model, refunds, settlement batches and
reconciliation, JWT auth and rate limiting at the gateway, Prometheus + Grafana, and the
React dashboard.
