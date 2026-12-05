.DEFAULT_GOAL := help
SHELL := /bin/bash

VENV        ?= .venv
PY          := $(VENV)/bin/python
COMPOSE     ?= docker compose
GATEWAY_URL ?= http://localhost:$${GATEWAY_PORT:-8000}

.PHONY: help venv env up down clean ps logs migrate verify test test-unit test-integration \
        lint format load psql redis-cli

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

venv: ## Create/refresh the local Python virtual environment (.venv)
	scripts/setup_venv.sh

env: ## Create .env from .env.example if it does not exist
	@test -f .env && echo ".env already exists" || (cp .env.example .env && echo "created .env")

up: ## Build images and start the whole stack in the background
	$(COMPOSE) up --build --detach --wait

down: ## Stop the stack (keeps database volumes)
	$(COMPOSE) down

clean: ## Stop the stack AND delete Postgres/Redis volumes
	$(COMPOSE) down --volumes --remove-orphans

ps: ## Show container status and health
	$(COMPOSE) ps

logs: ## Follow logs of all services
	$(COMPOSE) logs --follow --tail=100

migrate: ## Run database migrations
	$(COMPOSE) run --rm account-migrate

verify: ## Check that every infrastructure component communicates correctly
	$(PY) scripts/verify_infrastructure.py --base-url $(GATEWAY_URL)

test: test-unit ## Run unit tests

test-unit: ## Run unit tests (no infrastructure needed)
	$(PY) -m pytest tests/unit

test-integration: ## Run integration tests against the running stack
	$(PY) -m pytest tests/integration -m integration

load: ## Small load test against the gateway
	$(PY) -m tests.load.gateway_load --base-url $(GATEWAY_URL)

lint: ## Static checks
	$(VENV)/bin/ruff check .
	$(VENV)/bin/ruff format --check .

format: ## Auto-format and auto-fix
	$(VENV)/bin/ruff check --fix .
	$(VENV)/bin/ruff format .

psql: ## Open psql inside the Postgres container
	$(COMPOSE) exec postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

redis-cli: ## Open redis-cli inside the Redis container
	$(COMPOSE) exec redis redis-cli
