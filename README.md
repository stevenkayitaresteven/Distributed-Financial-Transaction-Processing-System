# Distributed Financial Transaction Processing System

Distributed systems. API communication. Cryptographic authentication. Transaction state
management. Fraud detection using machine learning. Financial settlement. Fault tolerance.
Event-driven architecture.

An event-driven, microservice platform that moves money safely. You can create accounts,
initiate payments and transfers, authorize or decline them, process them asynchronously,
maintain balances, detect fraud, refund, record every operation in a double-entry ledger,
and reconcile against settlement records and against external financial infrastructure:
a Binance Spot account is mirrored, read-only, into the same ledger.

> **Status: Phase 4 (an exchange as external financial infrastructure).** Money moves end
> to end (Phase 2: idempotent intake, a double-entry ledger that is the only source of
> balances, a transactional outbox to Redis Streams) and is watched live (Phase 3: a
> banking operations dashboard and `rules-v1`, a risk engine in shadow mode). Phase 4 adds
> `exchange-service`: it mirrors one Binance Spot account into the ledger, read-only, and
> proves after every sync that the ledger and Binance agree. A trade shows up as balanced
> postings within seconds, through Binance's user data stream. The Spot Testnet is the
> default; DFTPS never places an order or moves funds. Next: a PyTorch fraud model,
> measured against the rules before it may block a payment.

**DFTPS is private: it has one user, its owner.** It is not a public website or an
exchange for others. You create the owner once on your own computer (`make owner`), sign
in with a password and a 6-digit code from an authenticator app, and the gateway refuses
everyone else, on every route and the live WebSocket. Only the gateway and the dashboard
listen, on 127.0.0.1. See [Private: one owner](#private-one-owner).

**Its Binance key never reaches the Python services.** `dftps-signer`, a small Rust program
with no network, holds it sealed under your passphrase (Argon2id + XChaCha20-Poly1305),
signs DFTPS's read-only Binance requests with Ed25519 and refuses everything else. Every
sign-in, sync and use of the key goes into a hash-chained, append-only audit log. See
[The Binance key](#the-binance-key-dftps-signer) and [Audit logs](#audit-logs).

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
          +--------------+--------------+-----------------+
          |              |              |                 |
          v              v              v                 v
    PAYMENT SERVICE  ACCOUNT SERVICE  AUTH SERVICE*  EXCHANGE SERVICE** <- BINANCE SPOT
          |              |              |                 |              read-only: REST +
          +--------------+--------------+-----------------+              user data stream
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

    * The gateway answers only DFTPS's owner: a session (password + authenticator
      code) or the owner's API token. The services publish no port of their own.
   ** Its Binance requests are signed by dftps-signer (Rust, no network), which
      holds the key sealed and signs read-only requests only.
```

| Service | Port (127.0.0.1) | PostgreSQL schema | Responsibility |
|---|---:|---|---|
| `dashboard` | 3000 | n/a | Operations console: nginx serves the app and proxies `/v1` and the WebSocket to the gateway |
| `api-gateway` | 8000 | `auth` | The owner's sign-in and the check on every request; routes `/v1/*`; system health; event log and live WebSocket feed; request metrics, stream and availability reports |
| `account-service` | none | `accounts` | Accounts and their status; publishes `account.opened` |
| `payment-service` | none | `payments` | Transfers and deposits: idempotency keys, intake checks, payment state machine |
| `ledger-service` | none | `ledger` | Double-entry journal; authorizes funds; the only source of balances |
| `risk-service` | none | `risk` | Scores every payment (`rules-v1`, shadow mode), stores the reasons and features; publishes `risk.assessed` |
| `settlement-service` | none | `settlement` | Settlement and reconciliation (later phase) |
| `notification-service` | none | `notifications` | Tells both parties what happened; publishes `notification.sent` (webhooks later) |
| `exchange-service` | none | `exchange` | Mirrors one Binance Spot account into the ledger (read-only), reconciles it, listens to Binance's user data stream |
| `signer` | none (no network at all) | none: a sealed key file | `dftps-signer` (Rust): holds the Binance key and signs exchange-service's read-only Binance requests, over a Unix socket |

The services publish no port: nothing reaches them except through the gateway, which
answers only the owner. The gateway's interactive API docs are at
http://localhost:8000/docs once you are signed in to the dashboard in the same browser
(the session cookie belongs to `localhost`, whatever the port).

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
| Exchange | Binance Spot REST and WebSocket API (`httpx`, `websockets`), Ed25519 request signatures | External venue, mirrored read-only |
| Key custody | Rust (`dftps-signer`): `ed25519-dalek`, Argon2id and XChaCha20-Poly1305 (RustCrypto), `tokio`, `zeroize` | The Binance key, sealed at rest; signs read-only requests and nothing else |
| Audit logs | SHA-256 hash chains, append-only PostgreSQL tables, heads kept outside the database | Tamper-evident record of sign-ins, syncs and every use of the key |
| Owner sign-in | Argon2id (`argon2-cffi`, RFC 9106), TOTP (RFC 6238), HttpOnly SameSite=Strict session cookie, SHA-256-hashed tokens | One private owner; nobody else gets in |
| Testing | Pytest, Vitest, Playwright | Backend, frontend unit and browser end-to-end tests |
| Later phases | PyTorch, Prometheus + Grafana | Fraud model, monitoring |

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
make owner                      # 4. once: create YOUR owner account (password + authenticator app)
make verify                     # 5. prove every component communicates correctly
make demo                       # 6. the brief's example: transfer ₩100,000 from A to B
make seed                       # 7. demo accounts and payments for the dashboard
```

Then open the dashboard at **http://localhost:3000** and sign in with your password and
the 6-digit code from your authenticator app. To see the exchange mirror without a Binance
account, start the stack with `make up-fake-binance` instead (see
[Binance exchange mirror](#binance-exchange-mirror)).

`make verify` output (with `make up-fake-binance`):

```
  PASS  Gateway liveness api-gateway v0.1.0
  PASS  Owner only (sign-in required everywhere) anonymous 401 · foreign Host 400 · cross-site 403 · services not published
        ok   account-service        postgres=ok (5.86ms), redis=ok (5.56ms), outbox=ok (5.52ms)
        ok   payment-service        postgres=ok (5.06ms), redis=ok (0.85ms), consumer:dfps.ledger=ok, outbox=ok (4.59ms)
        ok   ledger-service         postgres=ok (5.54ms), redis=ok (7.11ms), consumer:dfps.payments=ok, consumer:dfps.accounts=ok, consumer:dfps.exchange=ok, consumer:dfps.diagnostics=ok, outbox=ok (6.6ms)
        ok   risk-service           postgres=ok (3.63ms), redis=ok (4.91ms), consumer:dfps.payments=ok, consumer:dfps.diagnostics=ok, outbox=ok (7.9ms)
        ok   settlement-service     postgres=ok (2.87ms), redis=ok (5.86ms)
        ok   notification-service   postgres=ok (5.87ms), redis=ok (4.88ms), consumer:dfps.payments=ok, consumer:dfps.diagnostics=ok, outbox=ok (5.84ms)
        ok   exchange-service       postgres=ok (6.94ms), redis=ok (6.18ms), consumer:dfps.ledger=ok, outbox=ok (5.94ms), binance=ok (0.94ms)
  PASS  System health (gateway -> services -> Postgres/Redis) 7 services + gateway healthy
  PASS  Schema-per-service isolation + Redis durability 7 schemas isolated; Redis 7.4.12 with AOF on
  PASS  PostgreSQL write/read via gateway account 79d4... written and read back
  PASS  Request ID propagation X-Request-ID echoed through gateway -> account-service
  PASS  Input validation and routing errors 422 on bad currency, 404 on unknown account and route
  PASS  Redis Streams fan-out (payment -> 3 consumers) consumed by all groups (~0.7ms each)
  PASS  Payment flow (outbox -> ledger -> payment -> notification) deposit + transfer completed in 162ms; 2 notified; books balance
  PASS  Risk engine scores the payment (shadow mode) rules-v1: score 0.00 (LOW), recommendation: No action
  PASS  Exchange mirror (Binance -> ledger, reconciled) Binance testnet: 3 assets reconciled with the ledger, user stream SUBSCRIBED
  PASS  Audit logs (hash chains intact) sign-ins 7 entries, exchange 13 entries, key use 14 entries: all intact (make audit checks every entry)
  PASS  Dashboard (nginx -> gateway, same-origin WebSocket) app shell + API + live WebSocket via http://localhost:3000

13/13 checks passed
```

With Binance off (the default), the exchange check passes as "not configured". With a
Binance key that is still locked, it fails and says `make binance-unlock`.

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
`make exchange-status`, `make exchange-sync`, `make exchange-rebaseline`, `make audit`,
`make binance-status`, `make down`,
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

### Upgrading to the Binance signer and audit logs

```bash
git pull
make up        # builds dftps-signer (Rust, inside Docker); migrate adds the two audit_log tables
make audit     # the audit logs start now: nothing before the upgrade is in them
```

Nothing changes until you move your Binance key into the signer: while
`BINANCE_API_SECRET` is set in `.env`, DFTPS keeps signing with it as before, and the
Security page says the key is in `.env`. To move it:

1. **A new Ed25519 key (recommended).** `make binance-key` makes it, prints its public key
   and asks for a passphrase. Register the public key on Binance (testnet: "Register
   Public Key"; live: Create API > Self-generated, reading only, restricted to your IP)
   and paste the API key Binance shows you.
2. Delete the `BINANCE_API_KEY` and `BINANCE_API_SECRET` values from `.env`, then
   `make up`, then `make binance-unlock` (after every start of DFTPS from now on).
3. A new API key is a new connection: the old mirror is retired and its history stays in
   the ledger; the new one opens from Binance's current balances. Delete the old HMAC key
   on Binance.

To keep your existing HMAC key instead (the mirror then carries on unchanged):
`make binance-key-import`, then step 2.

### Upgrading to the private, single-owner DFTPS

```bash
git pull
make venv      # new packages for the owner commands (argon2-cffi, segno)
make up        # migrate adds the gateway's "auth" schema; the services lose their ports
make owner     # create your owner: password, authenticator app, API token
make verify    # now uses that API token (.dftps/api-token)
```

Everything you had is kept. Until `make owner` runs, the dashboard shows only how to
create the owner, and the API answers 401. The services' own ports (8001 to 8007) are
gone: use the gateway, http://localhost:8000.

### Upgrading from Phase 3

`git pull` then `make up`. The `migrate` job creates the `exchange` schema and upgrades the
ledger (EXTERNAL accounts, external movements with their reference and time); existing
accounts, payments and ledger history are kept. Binance stays off until you set
`BINANCE_ENVIRONMENT` in `.env` (copy the Binance section from `.env.example`).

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
| `make verify`, `make seed`, `make demo`: `No API token for DFTPS` | Create the owner first: `make owner`. It writes the token to `.dftps/api-token`. |
| `make owner`: `Cannot reach DFTPS's database` | Start DFTPS first: `make up`. `refused the password`: `POSTGRES_PASSWORD` in `.env` is not the one the database was created with. |
| `make owner`: `The app's codes did not match` | The phone's clock is off. Set it to automatic (network) time and try again; nothing was saved. |
| Sign-in: `Wrong password or code.` with the right code | Same cause: the phone's clock. Each code also works only once: after a sign-in, wait for the next one. |
| Sign-in: `Too many wrong attempts` | After 5 wrong attempts in a row, sign-in pauses for 1 minute, then 2, 4, ... up to an hour. Wait, or `make owner-password` (lifts the pause). |
| Lost the phone with the authenticator | `make owner-reset`, then `make owner`. Your data stays; only the owner's credentials are replaced. |
| `make venv`: `Python >= 3.11 is required` | The `python3` on your PATH is too old. Activate a newer environment (`conda create -n dfps python=3.13 -y && conda activate dfps`) or run `PYTHON=python3.12 make venv`. |
| `make verify` / `make test`: `no virtual environment at .venv` | Run `make venv` first. |
| `make up`: `address already in use` or `port is already allocated` | Something on your machine already uses that host port. Set the matching variable in `.env` (`POSTGRES_PORT`, `REDIS_PORT`, `GATEWAY_PORT` or `DASHBOARD_PORT`) to a free port and run `make up` again. A `.env` created before the 15432/16379 defaults may still say `5432`/`6379`; update those lines, or delete `.env` and run `make env`. |
| `make up`: `migrate` exits with an error | `docker compose logs migrate` shows which service's migration failed and why. `password authentication failed` means the volume was created with a different `POSTGRES_PASSWORD` than `.env` now has: restore the old password, or `make clean`. |
| A service stays `unhealthy` | `make ps` shows which one; `docker compose logs <service>` shows why. `curl -s localhost:8000/health/system` names the failing dependency. If it is `exchange-service`, `make up` still reports the error, but the gateway, the dashboard and payments start without it: only `/v1/exchange` is unavailable. |
| A payment stays `PENDING` | An outbox relay or a consumer is not running. `/health/system` reports each service's `outbox` lag and `consumer:<stream>` checks; then `docker compose logs ledger-service payment-service`. |
| Dashboard: the top bar says `Live feed reconnecting` | The WebSocket to the gateway dropped; it retries with backoff (1 s up to 15 s) and pages poll in the meantime. `make ps` shows whether `api-gateway` is healthy. |
| Dashboard pages are empty | The database is new: run `make seed`, or send a payment from the Payments page. |
| Exchange page: `Mismatch` | Binance's balance changed without a mirrored movement: Earn, Convert, dust, a pair not in `BINANCE_SYMBOLS`, or a testnet reset (restarting the in-memory fake does the same). The difference is shown per asset and never absorbed. Once you accept Binance's balance, `make exchange-rebaseline` (or **Rebaseline** on the page) starts a new mirror. |
| Exchange page: `Blocked` | On live, the API key can do more than read (trade, transfer or withdraw). Create a new key with only "Enable Reading", put it in `.env` and run `make up`. |
| Exchange page: `Binance settings not understood`, or `make verify`: `Binance settings in .env` | `BINANCE_ENVIRONMENT` holds something other than `off`, `testnet` or `live`: usually the key and secret were typed on its line, separated by commas. Put each setting on its own line (see [Connect the Binance Spot Testnet](#binance-exchange-mirror)) and run `make up`. The message names stray punctuation or an invisible character pasted with the value (for example `U+200B ZERO WIDTH SPACE`) and suggests the name you probably meant; `sed -i 's/^BINANCE_ENVIRONMENT=.*/BINANCE_ENVIRONMENT=testnet/' .env` rewrites the line cleanly. Until then Binance stays off; anything that could be part of a key is never logged or shown. |
| Exchange page: `Key locked`, or `make verify`: `the Binance key is locked` | The signer starts locked after every start of DFTPS (and after `make binance-lock`). `make binance-unlock`. Nothing is signed or synced until then; the next sync catches up. |
| `make binance-unlock`: `wrong passphrase`, then `Too many wrong passphrases` | From the third wrong passphrase in a row, each attempt waits (1 second, doubling, up to 5 minutes). A lost passphrase cannot be recovered, by design: `make binance-key-delete`, delete the key on Binance, `make binance-key`. |
| Exchange page: `No usable key` | The detail says which: no key yet (`make binance-key`), no API key entered for it (`make binance-api-key`), or the signer is not running (`make ps`; `docker compose logs signer` says why). |
| `make audit`: `CHANGED` | An entry of that log was changed, removed or rewritten since it was written (or since an earlier `make audit`). The message names the first entry that differs. A log cannot be repaired, which is the point: keep the output, and find out what wrote to the database or the signer's volume. After `docker compose down -v` (it deletes every volume), the logs are gone for real: move `.dftps/audit-anchors.jsonl` aside. `make clean` does that for the two logs it deletes. |
| Exchange page: `Error` or `Rate limited` | The detail names the cause: usually a wrong key or secret, or the wrong environment for the key (a testnet key on live). When Binance's request weight is used up, DFTPS sends nothing until the `Retry-After` Binance gave, then resumes on its own. |
| Start over from an empty database | `make clean` (deletes the volumes), then `make up`. |

## Private: one owner

DFTPS is for its owner alone: your Binance account, your books. It is not a public
website, an exchange for customers, or a multi-user platform, so it has exactly one
account, and nothing on the web can create it.

```bash
make owner            # create the owner: password, authenticator app, API token (once)
make owner-status     # last sign-in, wrong attempts, browsers signed in, API token
make owner-password   # choose a new password (signs every browser out, lifts a pause)
make owner-signout    # sign every browser out
make owner-token      # new API token for scripts (the old one stops working)
make owner-reset      # delete the owner to start over, for example after losing the phone
```

`make owner` asks for a password (12 characters or more), shows a QR code for an
authenticator app (Google Authenticator, Microsoft Authenticator, 1Password, Aegis...)
and asks for one of its codes to prove the app is set up. Nothing is saved until then.

| Who | How they prove they are the owner |
|---|---|
| You, in the dashboard | Password + the app's 6-digit code. You get a session cookie that page scripts cannot read (HttpOnly), that other sites cannot make your browser send (SameSite=Strict), and that ends after 30 minutes without use and 12 hours at most. |
| Your scripts (`make verify`, `make seed`, `make exchange-sync`...) | The API token `make owner` wrote to `.dftps/api-token` (readable by your user only), sent as `Authorization: Bearer`. |

What the gateway checks on every request, the WebSocket included:

1. **The Host** is this computer (`localhost`, `127.0.0.1`): a web page that points its
   own domain at your machine (DNS rebinding) gets 400.
2. **A browser's request that changes something** comes from the dashboard's own origin:
   another site cannot make your signed-in browser act for it (403).
3. **The owner's session or token**, on everything but `/health/live`, `/health/ready`
   and the sign-in endpoints (401). An open live feed checks again every minute and
   closes once you sign out.

How it is stored: the password as an Argon2id hash (RFC 9106: 64 MiB, 3 passes, 4 lanes,
through `argon2-cffi`, the reference C implementation); sessions and the API token as
SHA-256 hashes of 256-bit random values, so a copy of the database signs nobody in. A
code is accepted once (RFC 6238 replay protection), and after 5 wrong attempts in a row
sign-in pauses: 1 minute, then doubling, up to an hour.

Every sign-in, failed attempt (and the pause it caused), sign-out, password change, new API
token, sign-out everywhere and reset is written to the owner's audit log, with the
browser's address and user agent. A session or token shows there only as the first 12 hex
digits of its SHA-256. See [Audit logs](#audit-logs).

Only the gateway (8000) and the dashboard (3000) publish a port, on 127.0.0.1. Keep it
that way: DFTPS mirrors your Binance account and is meant for this computer.

## The Binance key: dftps-signer

DFTPS's Binance key is in one place: `dftps-signer`, a small Rust program in a container
of its own. exchange-service sends it the request it wants to make; the signer checks it
against a fixed list of reads, signs it, and sends back the signature. The private key never
leaves the signer: not to Python, not to the database, not to a log.

```
exchange-service --(Unix socket: "sign GET /api/v3/account ...")--> dftps-signer
                 <--(the signature, or a refusal)-------------------  no network, read-only
                                                                      filesystem, no capabilities
```

```bash
make binance-key          # a new Ed25519 key: prints the public key for Binance, asks for the API key, seals it
make binance-unlock       # after every start of DFTPS: your passphrase opens the key, in the signer's memory only
make binance-status       # which key, locked or not, and what it may sign
make binance-lock         # lock now: nothing is signed until the next unlock
make binance-api-key      # enter the API key later, if Binance had not shown it yet
make binance-public-key   # print the public key again
make binance-passphrase   # re-seal the key under a new passphrase
make binance-key-import   # seal an existing HMAC key and secret instead (then empty them in .env)
make binance-key-delete   # delete the sealed key (delete it on Binance too)
make binance-audit        # the newest entries of the key-use log
```

The commands ask for what they need and echo nothing. Never paste a key, secret or
passphrase anywhere else: not into `.env`, a chat, an issue or a screenshot.

| Layer | What protects the key |
|---|---|
| **Ed25519, made in the signer** | Binance only ever gets the public key. With an HMAC key, Binance holds the same secret you do; with Ed25519 nothing it holds can sign for you, and a signature does not reveal the key. Binance's own documentation recommends Ed25519 and calls HMAC keys deprecated. |
| **Sealed at rest** | The key file is encrypted with XChaCha20-Poly1305 under a key derived from your passphrase (12 characters or more) with Argon2id: RFC 9106's recommended 64 MiB, 3 passes and 4 lanes, a random salt per file. The whole header is authenticated, so changing any byte, or asking for weaker Argon2 settings, makes opening fail. A copy of the volume or a backup is useless without the passphrase. |
| **Locked after every start** | The opened key exists only in the signer's memory, after `make binance-unlock`, and is wiped (`zeroize`) on lock and on exit. Unlocking automatically would mean storing the passphrase next to the sealed key, which undoes the sealing. |
| **Signs reads only** | The signer's own allowlist: `/api/v3/account`, `/api/v3/myTrades`, deposit and withdrawal history, the key's `apiRestrictions`, and the user data stream subscription; a signed request is valid for at most 60 seconds. An order, a transfer or a withdrawal is refused and logged, whatever the key may do on Binance, even if the rest of DFTPS were taken over. Changing that means changing `signer/src/policy.rs` and rebuilding. |
| **Isolated** | No network at all (`network_mode: none`), a read-only filesystem, every capability dropped, its own user. Only exchange-service's group can open its socket, and only the signer's own user (`make binance-*`) may unlock or lock it, checked with the socket's peer credentials: exchange-service cannot try passphrases. From the third wrong passphrase in a row, each attempt waits, up to 5 minutes. |
| **Every use is logged** | Started, unlocked, wrong passphrase, locked, signatures (counted per endpoint every 10 minutes), every refusal, every change to the key: the key-use log, hash-chained, in the signer's volume (see [Audit logs](#audit-logs)). |

`make clean` keeps the sealed key: it deletes the database, not the signer's volume.
`docker compose down -v` deletes every volume, the sealed key included; you would then
make and register a new one. With the fake Binance (`make up-fake-binance`), the signer
keeps a separate key for the fake, in files of its own, and never touches yours.

## Audit logs

DFTPS keeps three logs of what happened to it. Each is a hash chain: every entry holds
the SHA-256 of the one before it, so changing, removing or reordering an entry breaks every
link after it, and the check names the first entry that differs.

| Log | Where | What it records |
|---|---|---|
| `owner` | PostgreSQL, `auth.audit_log` | Sign-ins, failed attempts and pauses, sign-outs, password changes, new API tokens, sign-out everywhere, owner created or reset |
| `exchange` | PostgreSQL, `exchange.audit_log` | Which Binance key is in use and whether it is locked, each change of sync outcome, new activity mirrored, connection and reconciliation status changes |
| `signer` | the signer's volume | Every unlock, wrong passphrase, lock and key change, signatures per endpoint, every refusal |

```bash
make audit        # check every entry of all three logs, and keep their heads
```

```
owner     intact        7 entries  head 9b09e1804331a4b2...
exchange  intact       13 entries  head 35fd7d7b4569e98e...
signer    intact       14 entries  head 0b51cdb8157b90b6...

Heads kept in .dftps/audit-anchors.jsonl; the next make audit checks them.
```

- **Append-only in PostgreSQL itself**: a trigger refuses `UPDATE`, `DELETE` and
  `TRUNCATE` on both tables, as for the ledger. An entry about a state change (a
  connection or a reconciliation status) is written in the same transaction as the change,
  so neither exists without the other. Appends are serialised with an advisory lock.
- **Heads kept outside**: a chain only shows a change made inside it; whoever can write
  the database could recompute every hash after a change. So `make audit` keeps each
  chain's newest entry in `.dftps/audit-anchors.jsonl` and checks, every time, that the
  entries seen by earlier runs are still there, unchanged. To catch even a rewrite of
  everything, copy the heads it prints somewhere off this computer now and then.
- **One format for all three**, the signer's:
  `hash = SHA-256(prev || {"seq":N,"at":"...","event":"...","detail":{...}})`, with compact,
  key-sorted JSON and no floats, so one verifier checks the three, and the Rust signer
  checks a chain written by Python (tested both ways).
- **Never logged**: passwords, codes, passphrases, keys, secrets, whole session tokens.

The dashboard's **Security** page shows the Binance key (type, fingerprint, where it is
held, locked or not, its public key), whether each log is intact, and their newest entries.
The API: `GET /v1/audit` (the owner log) and `GET /v1/exchange/audit` (exchange and signer).
`make verify` checks the chains too.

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
| ![Exchange: Binance balances next to the ledger's mirrored wallet accounts, every asset matched, and the trades read from Binance, each posted to the ledger](docs/screenshots/exchange.webp) | ![The ledger journal filtered to exchange postings: each Binance trade and fee as a balanced transaction between the wallet and trading or fee accounts](docs/screenshots/exchange-journal.webp) |
| **Exchange.** Binance and the ledger, side by side, per asset | **Ledger.** Every Binance trade as balanced postings |

| Section | Page | What it shows |
|---|---|---|
| Overview | **Overview** | Total customer balance, volume, successful, failed and pending payments, volume over time, ledger integrity, risk alerts, recent activity, infrastructure status |
| | **Accounts** | Accounts with their status and ledger balance; search, open, freeze and unfreeze. An account's page has its statement, payments, risk scores and notifications |
| Transactions | **Payments** | New transfer or deposit (sent with a fresh idempotency key), and every payment, filterable. A payment's page shows its journey across the services, status history, ledger postings, risk assessment and the messages sent |
| | **Transfers** | Quick transfer, the median time from creation to each stage, and a live tracker of each payment's stages: created, risk scored, ledger, settled, notified |
| | **Ledger** | The journal with debit and credit columns, every ledger balance, and the trial balance: Σ Debit = Σ Credit per currency |
| | **Exchange** | The Binance connection: each asset's balance on Binance next to the ledger's mirror and the difference, the user data stream, every trade, deposit and withdrawal read with its ledger status, reconciliation history and sync runs; **Sync now** and **Rebaseline** |
| Analytics | **Risk Engine** | Assessments per score band, rule hits, outcome by level, and alerts with each rule's reason and a recommendation (`Flag for manual review` for high risk) |
| | **Analytics** | Outcomes over time, completed value, settlement latency percentiles, amount distribution, mix of transfers and deposits, most active accounts |
| | **Reports** | Daily and monthly volume, outcome ratios, settlement latency, and the reconciliation of completed payments against posted ledger transactions; every table exports to CSV |
| System | **Infrastructure** | Health and an hour of availability for the gateway, seven services, PostgreSQL and Redis; requests, errors and p95 latency per service; each Redis stream with its consumer groups' lag and pending messages |
| | **Event Logs** | Every event on the bus, newest first, filtered by stream, type, payment, account or correlation ID |
| | **Security** | The Binance key (Ed25519 or HMAC, in the signer or in `.env`, locked or not, its public key), whether each audit log is intact, and the newest entries of the owner, exchange and signer logs |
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

## Binance exchange mirror

`exchange-service` connects DFTPS to its first piece of external financial
infrastructure: one Binance Spot account. It reads the account, posts every movement to
the double-entry ledger, and proves after every sync that the ledger and Binance agree.
It **only reads**. There is no code path that places an order, transfers or withdraws,
and on live it refuses to use a key that could.

```
BINANCE SPOT  (the Spot Testnet by default)
  REST  /api/v3/account, /api/v3/myTrades              every 60 s, and on demand
  SAPI  apiRestrictions, deposit and withdraw history     live only
  WS    userDataStream.subscribe.signature              a doorbell: "something changed"
     |
     v
EXCHANGE SERVICE  (schema exchange)
  1. key check (live): a key that can trade, transfer or withdraw -> BLOCKED, nothing read
  2. snapshot every balance; the first snapshot becomes the opening balance
  3. new trades (a fromId cursor per symbol); on live, deposits and withdrawals
  4. ONE database transaction: the records + outbox events
  5. reconcile: Binance's snapshot against the ledger's wallet accounts
     |
     |  dfps.exchange   exchange.opening_balance.recorded, exchange.trade.executed,
     |                  exchange.deposit.credited, exchange.withdrawal.completed
     v
LEDGER SERVICE    one balanced transaction per asset and reason, with a unique reference
     |
     |  dfps.ledger     ledger.external.posted
     v
EXCHANGE SERVICE  marks the record POSTED; the Exchange page refreshes
```

**How the ledger holds it.** Each connection (one API key, one Binance account) gets,
per asset, a **wallet** account (kind `EXTERNAL`) whose balance must equal what Binance
reports, and a contra account (kind `SYSTEM`) for each reason a balance changes: opening
balance, transfers in and out, trading, and fees. Every crypto asset has 8 decimals in
integer minor units (1 BTC = 100,000,000); an amount with more precision is flagged
`UNREPRESENTABLE`, never rounded. Buying 1.2 ETH at 3,125.40 USDT with a 0.0012 ETH fee
posts three balanced transactions:

| Ledger transaction | Debit | Credit |
|---|---|---|
| `EXCHANGE_TRADE` 1.20000000 ETH | trading · ETH | wallet · ETH |
| `EXCHANGE_TRADE` 3,750.48000000 USDT | wallet · USDT | trading · USDT |
| `EXCHANGE_FEE` 0.00120000 ETH | wallet · ETH | fees · ETH |

**Reconciliation.** After every sync, per asset:
`expected = ledger wallet balance + movements still queued for the ledger - withdrawals in flight`,
compared with Binance's free + locked balance. A first difference is `CHECKING` (the
snapshot and the history are two reads, and something can land between them); it
becomes `MISMATCH` only when newer evidence still disagrees. A difference is reported,
never absorbed: there is no adjusting entry. **Rebaseline** retires the mirror and opens a
new one from Binance's current balances; the old accounts and their history stay in the
ledger.

**Modes** (`BINANCE_ENVIRONMENT` in `.env`):

| Mode | What it does |
|---|---|
| `off` (default) | The service runs and reports "not configured"; nothing is sent to Binance |
| `testnet` | The Binance Spot Testnet (testnet.binance.vision): play money. Balances and trades are mirrored; the testnet has no deposits or withdrawals |
| `live` | Your real account, with a **read-only key**. Before every sync DFTPS reads the key's permissions (`apiRestrictions`); a key that can trade (spot, margin, futures, options), transfer or withdraw blocks the connection until it is replaced. Permissions are checked every time because they can be changed on Binance's website at any moment |

The key is held by `dftps-signer` (see [The Binance key](#the-binance-key-dftps-signer)):
exchange-service asks it to sign each request and never sees the key. The database and the
dashboard show only a fingerprint, the first 16 hex digits of the API key's SHA-256. Until
the signer is unlocked nothing is synced, and the Exchange page says the key is locked.

**Try it without a Binance account.** `tests/support/fake_binance.py` is an offline
Binance: the REST endpoints and the WebSocket API that DFTPS uses, with the same signature
checks (Ed25519 and HMAC), timestamp window, request-weight headers and key permissions.

```bash
make up-fake-binance            # the stack, with exchange-service on the fake Binance
```

It replaces `make up`, and gives the signer an Ed25519 key for the fake, registered and
unlocked. Running `make up` afterwards removes the fake's container and puts
exchange-service back on what `.env` says (`BINANCE_ENVIRONMENT`, off by default). The
ledger keeps what was mirrored. Open http://localhost:3000/exchange, then make something
happen:

```bash
curl -s -X POST localhost:9000/fake/trade -H 'content-type: application/json' \
     -d '{"symbol": "ETHUSDT", "side": "BUY", "qty": "0.5", "price": "3000", "commission": "0.0005", "commission_asset": "ETH"}'
```

Within seconds the trade is on the Exchange page, posted and reconciled. `/fake/adjust`
changes a balance behind DFTPS's back (a mismatch). `FAKE_BINANCE_MODE=live make
up-fake-binance` adds deposits, withdrawals and the key-permission check (`/fake/deposit`,
`/fake/withdraw`, `/fake/permissions`; all at http://localhost:9000/docs). The fake keeps
its account in memory, so restarting its container is a "testnet reset".

**Connect the Binance Spot Testnet.**

1. In `.env`, set `BINANCE_ENVIRONMENT=testnet`, on its own line. Leave `BINANCE_API_KEY`
   and `BINANCE_API_SECRET` empty: the key goes into the signer, not into `.env`.
2. `make up`, then `make binance-key`. Choose a passphrase (12 characters or more; it
   seals the key, and nobody can recover it for you). It prints a public key.
3. Log in at https://testnet.binance.vision with GitHub, choose "Register Public Key",
   paste the public key, and give it reading permission only if you are asked.
4. Paste the API key Binance shows at the `make binance-key` prompt. The key is sealed and
   unlocked; `make exchange-status` shows the first sync.
5. After every start of DFTPS (`make up`, a reboot): `make binance-unlock`.

For `live`: `BINANCE_ENVIRONMENT=live`, `make binance-key` (it replaces the testnet key
after asking), and on binance.com: Account > API Management > Create API >
Self-generated. Paste the public key, enable reading only (no trading, no withdrawals),
and restrict the key to your IP address.

**Korea.** Binance is not a virtual asset service provider registered with Korea's
Financial Intelligence Unit (KoFIU). Do not use DFTPS to offer Binance-backed services
to anyone in Korea. Mirroring your own account read-only is your own decision, and no
Korean investor protection covers funds held on Binance. For a Korean deployment the next
adapter is a registered exchange such as Upbit (KRW through K Bank): the ledger accounts,
events (each carries a `venue`) and reconciliation are not specific to Binance.

**Known limitations.**

- Activity DFTPS does not mirror changes Binance's balance without a ledger entry, so it
  shows up as a mismatch: Simple Earn, Convert, dust conversion, staking, transfers to
  the Funding or Futures wallets, and trades on pairs outside `BINANCE_SYMBOLS`. That is
  deliberate. Rebaseline once you accept the new balance.
- The testnet is reset from time to time. Afterwards every asset is a mismatch until you
  rebaseline.
- Deposits and withdrawals are mirrored on live only: the testnet has no wallet (SAPI)
  endpoints.
- Deposit and withdrawal history is read once a minute (Binance weighs those endpoints
  heavily), or right away when the user data stream reports a balance change.
- One Binance account per stack, Spot wallet only.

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

Every route except `/health/live`, `/health/ready` and `/v1/auth/*` needs the owner: the
dashboard's session cookie, or the API token:

```bash
curl -H "Authorization: Bearer $(cat .dftps/api-token)" http://localhost:8000/v1/accounts
```

| Method | Path (via gateway) | Description |
|---|---|---|
| GET | `/v1/auth/session` | Is there an owner, and is this caller signed in as them (always 200) |
| POST | `/v1/auth/login` | `{"password", "code"}`: sets the session cookie; 401 wrong password or code (never says which), 429 + `Retry-After` while paused |
| POST | `/v1/auth/logout` | Ends this browser's session |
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
| GET | `/v1/balances?account_id=&kind=&currency=&limit=&offset=` | Many balances at once (repeat `account_id`); `kind=CUSTOMER`, `SYSTEM` or `EXTERNAL` (exchange wallets) |
| GET | `/v1/ledger/accounts/{account_id}/postings?limit=&offset=` | Statement: postings, newest first, with `balance_after` |
| GET | `/v1/ledger/transactions?account_id=&payment_id=&status=&kind=&limit=&offset=` | The journal: transactions with their postings, newest first; `kind` (repeatable) includes `EXCHANGE_OPENING`, `EXCHANGE_TRADE`, `EXCHANGE_FEE`, `EXCHANGE_DEPOSIT` and `EXCHANGE_WITHDRAWAL` |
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
| GET | `/v1/exchange/status` | The Binance connection, last sync, user data stream, and the latest reconciliation with one line per asset; setup guidance when off |
| GET | `/v1/exchange/balances` | Binance's balances (exact decimals and minor units), each with its ledger account and reconciliation status |
| GET | `/v1/exchange/trades?symbol=&ledger_status=&connection_id=&limit=&offset=` | Trades read from Binance, with their ledger status |
| GET | `/v1/exchange/deposits?connection_id=&limit=&offset=` | Deposits read from Binance (live) |
| GET | `/v1/exchange/withdrawals?connection_id=&limit=&offset=` | Withdrawals read from Binance (live), including those still in flight |
| GET | `/v1/exchange/reconciliation?connection_id=&limit=&offset=` | Reconciliation runs, newest first |
| GET | `/v1/exchange/sync-runs?connection_id=&limit=&offset=` | Sync runs: trigger, outcome, records read, request weight used |
| POST | `/v1/exchange/sync` | Sync now (202) |
| POST | `/v1/exchange/rebaseline?confirm=true` | Retire the current mirror; the next sync takes a new opening balance (422 without `confirm=true`) |
| POST | `/v1/diagnostics/events` | Publish a test event (dev only, `DIAGNOSTICS_ENABLED=true`) |
| GET | `/v1/diagnostics/events/{id}` | Which consumer groups processed it |

Amounts are integers in the currency's minor unit (KRW has none, so `100000` is
₩100,000; `1234` USD is $12.34), strictly positive, at most 10^15. Strings and decimals
are rejected. Crypto assets in the ledger have 8 decimals: `100000000` BTC is 1 BTC.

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

### Private by design: one owner

| Decision | Why |
|---|---|
| **One owner, created on the machine, never on the web** | There is no sign-up page to find, and no race to claim the first account: whoever can run `make owner` already holds this computer and its `.env`. The database allows one owner row and no more. |
| **Server-side sessions, not JWTs** | One owner on one machine gains nothing from stateless tokens, and loses instant sign-out. A session is a random 256-bit value in an HttpOnly cookie; the database keeps only its SHA-256 hash, and deleting the row ends it on the spot. |
| **Password + authenticator code** | A leaked or guessed password alone signs nobody in. TOTP is offline, works with any authenticator app, and each code is accepted once. |
| **Argon2id from the reference C implementation** | Memory-hard (64 MiB per guess), the RFC 9106 recommendation, through `argon2-cffi`, which binds the Password Hashing Competition's own code. Weaker hashes are upgraded at the next sign-in. |
| **Origin and Host checks instead of CSRF tokens** | SameSite=Strict already keeps the cookie off other sites' requests; checking `Origin` against `Host` on every state-changing request and WebSocket handshake covers the rest, and the Host allowlist stops DNS rebinding. Scripts that send the bearer token are not browsers and are not checked. |
| **The services publish no port** | The gateway's check is the only door: there is no way around it on 127.0.0.1:8001-8007. |
| **No custom cryptography** | Binance fixes its own protocol (TLS, plus HMAC-SHA256, RSA or Ed25519 request signatures). DFTPS uses standard algorithms (Ed25519, Argon2id, XChaCha20-Poly1305, SHA-256) through maintained libraries, several with public third-party audits: home-made ciphers or protocols would only be weaker. |

### Phase 4: an exchange as external financial infrastructure

| Decision | Why |
|---|---|
| **Mirror, never act** | The service has no order, transfer or withdrawal code at all, and on live it checks the key's permissions before every sync. A bug, or a stolen database, cannot move money on Binance. |
| **The Spot Testnet is the default; live needs a read-only key** | Everything can be tried with play money. On live, a key that can do more than read is refused, not just warned about. |
| **The opening balance is a posting, with a cutoff** | The first snapshot is posted as `EXCHANGE_OPENING`, and its `updateTime` is the cutoff: only activity after it is posted, so no trade is counted in both. On live, wallet history is read before and after the snapshot, and if anything moved in between, the opening is retried at the next sync. |
| **Exchange-service never writes the ledger** | It publishes events through its outbox; the ledger posts each movement under a unique `reference` (`binance:<connection>:trade:<symbol>:<trade id>:...`, one per leg), so a redelivered event or a trade read twice cannot post twice, and replies `ledger.external.posted`. |
| **Differences are reported, never absorbed** | No automatic adjusting entry, ever. A difference is `CHECKING` until newer evidence confirms it, and the evidence is as old as the older of the balance snapshot and the wallet history, so a deposit that lands between the two reads is not a false alarm. |
| **The user data stream is a doorbell, not a source** | A WebSocket event only says "something changed"; the sync then reads REST, the one source of truth. A dropped or duplicated WebSocket message cannot corrupt the books, and the scheduled sync covers a dead socket. The dashboard's live feed works the same way. |
| **A connection per key; rebaseline instead of edit** | Ledger account IDs are derived (uuid5) from the connection, asset and role, so both services agree without asking each other. A rebaseline retires a connection and opens new accounts; the ledger stays append-only and the old mirror stays auditable. |
| **A fake Binance for tests and demos** | It checks signatures, timestamps and key permissions like Binance does, so CI runs the whole flow offline and no test ever touches a real account. |

### The Binance key and the audit logs

| Decision | Why |
|---|---|
| **A separate signer, the only holder of the key** | The Python services, the database and the logs never see the key, so a bug or a compromise there leaks nothing that can sign. The signer is small, does one thing, and has no network to send a key anywhere. |
| **Rust, not C or C++** | The signer reads requests from another process and holds a secret: exactly where C's buffer overflows and use-after-free bugs hurt most. Rust gives the same control over memory (no garbage collector leaving copies of the key, `zeroize` on drop) with memory safety checked by the compiler. The owner's password hashing keeps the reference C Argon2 through `argon2-cffi`, a narrow, well-reviewed binding. |
| **Ed25519 over HMAC** | With HMAC, Binance stores the same secret that signs; with Ed25519 it stores only the public key. Signatures are deterministic, so there is no per-signature random number to get wrong. Binance recommends Ed25519 and has deprecated HMAC keys; an HMAC key you already have still works (`make binance-key-import`). |
| **Read-only enforced where the key is** | The allowlist is in the signer, so even a fully taken-over exchange-service can only get account reads signed. On live, DFTPS also refuses a key that Binance says can trade or withdraw: two independent checks. |
| **A passphrase at every start** | Unattended unlocking would put the passphrase on disk next to the sealed key. The cost is `make binance-unlock` after a restart; no activity is lost, the next sync catches up. |
| **Tamper-evident logs, not just logs** | A hash chain shows any change to an entry, append-only triggers stop the ordinary ways of making one, and heads kept outside the database catch a rewrite of a whole log. One format and one verifier for all three logs. |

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
│   ├── api_gateway/            the owner's sign-in (auth/, `make owner`), reverse proxy, /health/system, event log + WebSocket, ops reports
│   ├── account_service/        accounts API, freeze/unfreeze, account.opened via outbox
│   ├── payment_service/        transfers/deposits, idempotency, intake, state machine
│   ├── ledger_service/         double-entry book, balances, statements, trial balance
│   ├── risk_service/           rules-v1 risk scoring in shadow mode, assessments API
│   ├── settlement_service/
│   ├── notification_service/   messages to both parties of a payment
│   └── exchange_service/       Binance mirror: client, signer client, sync engine, user data stream, reconciliation, audit log
│   (each service with a database: app/models.py + migrations/ with its own Alembic history)
├── shared/
│   ├── schemas/                health contracts, currency rules, Amount type, exchange ledger account IDs
│   ├── events/                 envelope, contracts, outbox relay, Redis Streams consumer
│   └── utilities/              config, database, redis, logging, health, app factory, migrations, audit_chain
├── signer/                     dftps-signer (Rust): sealed keystore, Ed25519/HMAC signing, read-only policy, socket daemon, key-use log
├── infrastructure/
│   ├── docker/                 one Dockerfile for every Python service
│   ├── postgres/init/          creates one schema per service
│   └── redis/                  durable broker configuration
├── frontend/dashboard/         operations dashboard: React + TypeScript, nginx image, Playwright e2e
├── docs/screenshots/           the images in this README
├── tests/
│   ├── unit/                   no infrastructure needed
│   ├── integration/            run against the live stack
│   ├── support/                an offline fake Binance (REST + WebSocket API)
│   └── load/                   async load generator
├── scripts/                    setup_venv.sh, verify_infrastructure.py, audit.py, demo_transfer.py, seed_demo_data.py,
│                               owner_token.py, fake_binance_key.py
├── docker-compose.yml
├── docker-compose.fake-binance.yml   the stack on the fake Binance (make up-fake-binance, CI)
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
make test-unit          # 287 tests, no Docker required
make dashboard-check    # dashboard: typecheck, 38 Vitest tests, production build
make up-fake-binance    # then (make up works too; the exchange tests skip without the fake):
make owner              # the tests call DFTPS as its owner (.dftps/api-token)
make test-integration   # 64 tests against the live stack
make verify             # end-to-end infrastructure check (13 checks)
make audit              # every entry of the three audit logs
make e2e                # 11 Playwright tests drive the dashboard in Chromium (see below)
make demo               # the brief's example, with safety checks
make load               # small load test through the gateway
make lint
```

The signer's 27 Rust tests need a Rust toolchain (`cd signer && cargo test`); CI runs
them with `cargo fmt --check` and `cargo clippy -D warnings`.

What the integration suite proves:

- **Only the owner gets in**: every route answers 401 without the API token, a foreign
  Host gets 400, a cross-site write 403, the live WebSocket refuses the handshake, and no
  service answers on its own port. The unit tests add the RFC 6238 test vectors, Argon2id
  parameters, the lockout, session expiry, replay protection and `make owner` itself.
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
- **The Binance mirror**, against the fake: the opening balance lands in the ledger's
  wallet accounts; a trade (0.5 ETH for 1,500 USDT, fee 0.0005 ETH) posts exactly three
  balanced transactions and reconciles; a balance changed behind DFTPS's back is a
  `MISMATCH` of exactly that amount, never absorbed, until a rebaseline. Unit tests cover
  request signing (against Binance's documented example), key permissions, rate limits
  and clock drift, minor-unit conversion, each record's postings, the user data stream,
  and every reconciliation state.
- **The Binance key never leaves the signer** (its own Rust tests, and Python tests
  against the real `dftps-signer` binary): it starts locked, refuses an order, a transfer
  or a withdrawal whatever the key may do, takes unlock and lock only from its own user,
  pauses after wrong passphrases, and refuses a key file with one changed byte or weaker
  Argon2 settings. Its Ed25519 signatures match RFC 8032's test vectors and its HMAC
  signatures Binance's documented example; the fake Binance checks Ed25519 signatures
  with a separate implementation, RFC 8032's reference code.
- **The audit logs**: each is intact and only the owner reads it; PostgreSQL refuses to
  update, delete or truncate either table; a change to any entry is reported at that
  entry; and a chain written by Python verifies in Rust, and the reverse.
- **What the dashboard reads**: one transfer's journey through every service under a
  single correlation ID, the event log's filters and cursor, the live WebSocket
  delivering `payment.created` and `payment.completed`, statistics counting the new
  payment, risk scores (`LARGE_AMOUNT` flags a ₩5,000,000 transfer, which still
  completes), and every operational report.

The browser tests sign in once through the sign-in form (set `DFTPS_OWNER_PASSWORD` and
`DFTPS_OWNER_TOTP_SECRET` to an owner made with
`python -m services.api_gateway.app.owner create --from-env`, as CI does), check that a
signed-out browser sees only the sign-in form, sign in and out again, send a transfer
from the Transfers page and follow it to `Completed`
and a balanced ledger entry, see a transfer larger than the balance declined, check the
Exchange page's reconciliation and Sync now, check that the Security page shows every
audit log intact, and open every page with no console errors.

Integration tests skip themselves when the stack is not running. CI runs lint and the
unit tests, the signer's Rust checks and tests, checks and builds the dashboard, then
starts the whole stack on the fake Binance (with a signer key made for it) and runs
`verify`, the integration tests, the demo, `make audit` and the browser tests. No test
talks to the real Binance.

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

**Next for the exchange: an Upbit adapter.** Upbit is a virtual asset service provider
registered in Korea, with KRW through K Bank. It plugs into the same ledger accounts,
events and reconciliation, and makes KRW, the ledger's home currency, part of the
mirrored books.

**Later phases:** refunds (as reversing ledger transactions, never edits), settlement
batches and reconciliation with external banks, signed (HMAC) webhooks, rate limiting at
the gateway, and Prometheus + Grafana.
