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

.PHONY: help venv env up down clean ps logs migrate verify demo test test-unit test-integration \
        lint format load psql redis-cli check-venv

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

check-venv:
	@test -x $(PY) || { echo "error: no virtual environment at $(VENV). Run 'make venv' first." >&2; exit 1; }

venv: ## Create/refresh the local Python virtual environment (.venv)
	scripts/setup_venv.sh

env: ## Create .env from .env.example if it does not exist
	@test -f .env && echo ".env already exists" || (cp .env.example .env && echo "created .env")

up: ## Build images and start the whole stack in the background
	$(COMPOSE) up --build --detach --wait --remove-orphans

down: ## Stop the stack (keeps database volumes)
	$(COMPOSE) down

clean: ## Stop the stack AND delete Postgres/Redis volumes
	$(COMPOSE) down --volumes --remove-orphans

ps: ## Show container status and health
	$(COMPOSE) ps

logs: ## Follow logs of all services
	$(COMPOSE) logs --follow --tail=100

migrate: ## Run every service's database migrations
	$(COMPOSE) run --rm migrate

verify: check-venv ## Check that every infrastructure component communicates correctly
	$(PY) scripts/verify_infrastructure.py --base-url $(GATEWAY_URL)

demo: check-venv ## Run the brief's example: transfer ₩100,000 from Account A to Account B
	$(PY) scripts/demo_transfer.py --base-url $(GATEWAY_URL)

test: test-unit ## Run unit tests

test-unit: check-venv ## Run unit tests (no infrastructure needed)
	$(PY) -m pytest tests/unit

test-integration: check-venv ## Run integration tests against the running stack
	$(PY) -m pytest tests/integration -m integration

load: check-venv ## Small load test against the gateway
	$(PY) -m tests.load.gateway_load --base-url $(GATEWAY_URL)

lint: check-venv ## Static checks
	$(VENV)/bin/ruff check .
	$(VENV)/bin/ruff format --check .

format: check-venv ## Auto-format and auto-fix
	$(VENV)/bin/ruff check --fix .
	$(VENV)/bin/ruff format .

psql: ## Open psql inside the Postgres container
	$(COMPOSE) exec postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

redis-cli: ## Open redis-cli inside the Redis container
	$(COMPOSE) exec redis redis-cli
