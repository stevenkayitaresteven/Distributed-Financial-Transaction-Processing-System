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
        dashboard-install dashboard-dev dashboard-check e2e-install e2e \
        up-fake-binance exchange-status exchange-sync exchange-rebaseline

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

up-fake-binance: ## Start the stack with the exchange-service on a fake Binance (offline)
	$(COMPOSE) -f docker-compose.yml -f docker-compose.fake-binance.yml up --build --detach --wait --remove-orphans
	@echo "Dashboard: $(DASHBOARD_URL)/exchange   Fake Binance: http://localhost:9000/docs"

down: ## Stop the stack (keeps database volumes)
	$(COMPOSE) down --remove-orphans

clean: ## Stop the stack AND delete Postgres/Redis volumes
	$(COMPOSE) down --volumes --remove-orphans

ps: ## Show container status and health
	$(COMPOSE) ps

logs: ## Follow logs of all services
	$(COMPOSE) logs --follow --tail=100

migrate: ## Run every service's database migrations
	$(COMPOSE) run --rm migrate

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

exchange-status: ## Binance connection, sync and reconciliation status
	@curl -fsS $(GATEWAY_URL)/v1/exchange/status | $(PY) -m json.tool

exchange-sync: ## Sync the Binance account now
	@curl -fsS -X POST $(GATEWAY_URL)/v1/exchange/sync | $(PY) -m json.tool

exchange-rebaseline: ## After a Binance testnet reset: retire the mirror and start a new one
	@curl -fsS -X POST "$(GATEWAY_URL)/v1/exchange/rebaseline?confirm=true" | $(PY) -m json.tool

psql: ## Open psql inside the Postgres container
	$(COMPOSE) exec postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

redis-cli: ## Open redis-cli inside the Redis container
	$(COMPOSE) exec redis redis-cli
