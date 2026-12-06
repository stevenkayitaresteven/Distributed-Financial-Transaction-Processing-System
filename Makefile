.DEFAULT_GOAL := help
SHELL := /bin/bash

# Load .env (if present) so the ports you set there also reach the verify
# script and the integration tests, not only Docker Compose.
ifneq (,$(wildcard .env))
include .env
export $(shell sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' .env)
endif

VENV         ?= .venv
PY           := $(VENV)/bin/python
COMPOSE      ?= docker compose
GATEWAY_PORT ?= 8000
GATEWAY_URL  ?= http://localhost:$(GATEWAY_PORT)
DASHBOARD_PORT ?= 3000
DASHBOARD_URL  ?= http://localhost:$(DASHBOARD_PORT)
DASHBOARD_DIR  := frontend/dashboard

.PHONY: help venv env up down clean ps logs migrate verify demo test test-unit test-integration \
        lint format load seed psql redis-cli check-venv \
        owner owner-status owner-token owner-password owner-signout owner-reset \
        dashboard-install dashboard-dev dashboard-check e2e-install e2e \
        up-fake-binance exchange-status exchange-sync exchange-rebaseline \
        binance-key binance-api-key binance-key-import binance-unlock binance-lock \
        binance-status binance-public-key binance-passphrase binance-key-delete binance-audit audit

help: ## Show this help
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

check-venv:
	@test -x $(PY) || { echo "error: no virtual environment at $(VENV). Run 'make venv' first." >&2; exit 1; }

venv: ## Create/refresh the local Python virtual environment (.venv)
	scripts/setup_venv.sh

env: ## Create .env from .env.example if it does not exist
	@test -f .env && echo ".env already exists" || (cp .env.example .env && echo "created .env")

up: ## Build images and start the whole stack (dashboard on http://localhost:3000)
	$(COMPOSE) up --build --detach --wait --remove-orphans
	@echo "Dashboard: $(DASHBOARD_URL)   API: $(GATEWAY_URL)/docs"
	@$(COMPOSE) exec -T signer dftps-signer ping 2>/dev/null | grep -q '(locked)' \
	  && echo "The Binance key is locked (it is after every start): make binance-unlock" || true

FAKE_COMPOSE := $(COMPOSE) -f docker-compose.yml -f docker-compose.fake-binance.yml

up-fake-binance: ## Start the stack with the exchange-service on a fake Binance (offline)
	$(FAKE_COMPOSE) up --build --detach --wait --remove-orphans
	$(PY) scripts/fake_binance_key.py --compose "$(FAKE_COMPOSE)"
	@echo "Dashboard: $(DASHBOARD_URL)/exchange   Fake Binance: http://localhost:9000/docs"

down: ## Stop the stack (keeps database volumes)
	$(COMPOSE) down --remove-orphans

clean: ## Stop the stack AND delete the Postgres/Redis data (the sealed Binance key stays)
	$(COMPOSE) down --remove-orphans
	docker volume rm --force dfps_postgres-data dfps_redis-data dfps_signer-socket
	@# The owner and exchange audit logs went with the database: set their heads aside
	@# (make audit would rightly report them gone). The signer's log is kept, and its heads.
	@if [ -s .dftps/audit-anchors.jsonl ]; then \
	  grep '"chain": "signer' .dftps/audit-anchors.jsonl > .dftps/audit-anchors.keep || true; \
	  cat .dftps/audit-anchors.jsonl >> .dftps/audit-anchors-before-clean.jsonl; \
	  mv .dftps/audit-anchors.keep .dftps/audit-anchors.jsonl; \
	  echo "Audit heads of the deleted logs: .dftps/audit-anchors-before-clean.jsonl"; \
	fi

ps: ## Show container status and health
	$(COMPOSE) ps

logs: ## Follow logs of all services
	$(COMPOSE) logs --follow --tail=100

migrate: ## Run every service's database migrations
	$(COMPOSE) run --rm migrate

# DFTPS is private: one owner, made here on this computer (never through the web).
OWNER := $(PY) -m services.api_gateway.app.owner

owner: check-venv ## Create DFTPS's one owner: password, authenticator app, API token
	@$(OWNER) create

owner-status: check-venv ## The owner: last sign-in, wrong attempts, sessions, API token
	@$(OWNER) status

owner-token: check-venv ## New API token for scripts in .dftps/api-token (old one stops working)
	@$(OWNER) token

owner-password: check-venv ## Choose a new password (signs every browser out)
	@$(OWNER) password

owner-signout: check-venv ## Sign every browser out
	@$(OWNER) signout

owner-reset: check-venv ## Delete the owner to start over (e.g. lost phone); data stays
	@$(OWNER) reset

verify: check-venv ## Check that every infrastructure component communicates correctly
	$(PY) scripts/verify_infrastructure.py --base-url $(GATEWAY_URL) --dashboard-url $(DASHBOARD_URL)

demo: check-venv ## Run the brief's example: transfer ₩100,000 from Account A to Account B
	$(PY) scripts/demo_transfer.py --base-url $(GATEWAY_URL)

test: test-unit ## Run unit tests

test-unit: check-venv ## Run unit tests (no infrastructure needed)
	$(PY) -m pytest tests/unit

test-integration: check-venv ## Run integration tests against the running stack
	$(PY) -m pytest tests/integration -m integration

seed: check-venv ## Fill the stack with demo accounts and payments for the dashboard
	$(PY) scripts/seed_demo_data.py --base-url $(GATEWAY_URL)

load: check-venv ## Small load test against the gateway
	$(PY) -m tests.load.gateway_load --base-url $(GATEWAY_URL)

lint: check-venv ## Static checks
	$(VENV)/bin/ruff check .
	$(VENV)/bin/ruff format --check .

format: check-venv ## Auto-format and auto-fix
	$(VENV)/bin/ruff check --fix .
	$(VENV)/bin/ruff format .

dashboard-install: ## Install the dashboard's npm dependencies (Node 22+)
	cd $(DASHBOARD_DIR) && npm ci

dashboard-dev: ## Dashboard with hot reload on http://localhost:5173 (stack must be up)
	cd $(DASHBOARD_DIR) && DFTPS_GATEWAY_URL=$(GATEWAY_URL) npm run dev

dashboard-check: ## Typecheck, unit-test and build the dashboard
	cd $(DASHBOARD_DIR) && npm run typecheck && npm test && npm run build

e2e-install: ## Download the browser the end-to-end tests drive (once)
	cd $(DASHBOARD_DIR) && npx playwright install chromium

e2e: ## Browser tests against the running dashboard (make up first)
	cd $(DASHBOARD_DIR) && DFTPS_DASHBOARD_URL=$(DASHBOARD_URL) npx playwright test

# The Binance key, in the signer's container (no network; the key never leaves it).
# Signer running: these run inside it. Not running yet (before make up): in a
# one-off container on the same volume. Interactive: they ask, nothing is echoed.
BINANCE_KEY_ENV = $(or $(filter testnet live,$(BINANCE_ENVIRONMENT)),testnet)
SIGNER = $(if $(shell $(COMPOSE) ps --status running --quiet signer 2>/dev/null),$(COMPOSE) exec signer dftps-signer,$(COMPOSE) run --rm --no-deps --entrypoint dftps-signer signer)

binance-key: ## New Ed25519 Binance key: shows the public key for Binance, then seals the key
	@$(SIGNER) new-key --environment $(BINANCE_KEY_ENV)

binance-api-key: ## Add the API key Binance showed for the public key
	@$(SIGNER) set-api-key

binance-key-import: ## Seal an existing HMAC API key + secret (then delete them from .env)
	@$(SIGNER) import-hmac --environment $(BINANCE_KEY_ENV)

binance-unlock: ## Unlock the Binance key (needed after every start of DFTPS)
	@$(SIGNER) unlock

binance-lock: ## Lock the Binance key now: nothing is signed until the next unlock
	@$(SIGNER) lock

binance-status: ## Which Binance key, locked or not, and what it may sign
	@$(SIGNER) status

binance-public-key: ## Print the Ed25519 public key (to register it on Binance again)
	@$(SIGNER) public-key

binance-passphrase: ## Re-seal the Binance key under a new passphrase
	@$(SIGNER) change-passphrase

binance-key-delete: ## Delete the sealed Binance key (also revoke it on Binance)
	@$(SIGNER) delete-key

binance-audit: ## The key-use log: every unlock, signature count and refusal, hash-chained
	@$(SIGNER) audit --tail 30

audit: check-venv ## Check all three audit logs (sign-ins, exchange, key use) and keep their heads
	@$(PY) scripts/audit.py --compose "$(COMPOSE)"

exchange-status: check-venv ## Binance connection, sync and reconciliation status
	@$(PY) scripts/call_gateway.py GET /v1/exchange/status --base-url $(GATEWAY_URL)

exchange-sync: check-venv ## Sync the Binance account now
	@$(PY) scripts/call_gateway.py POST /v1/exchange/sync --base-url $(GATEWAY_URL)

exchange-rebaseline: check-venv ## After a Binance testnet reset: retire the mirror and start a new one
	@$(PY) scripts/call_gateway.py POST "/v1/exchange/rebaseline?confirm=true" --base-url $(GATEWAY_URL)

psql: ## Open psql inside the Postgres container
	$(COMPOSE) exec postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

redis-cli: ## Open redis-cli inside the Redis container
	$(COMPOSE) exec redis redis-cli
