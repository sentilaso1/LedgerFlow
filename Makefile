SHELL := bash
COMPOSE := docker compose --env-file .env -f infra/docker-compose.yml --profile core
ifeq ($(OS),Windows_NT)
VENV_BIN := .venv/Scripts
DBT_BIN := .venv-dbt/Scripts
PY_BOOT := py -3.12
else
VENV_BIN := .venv/bin
DBT_BIN := .venv-dbt/bin
PY_BOOT := python3
endif

.DEFAULT_GOAL := help
.PHONY: help venv lint test dictionary up down smoke dbt-venv dbt-parse check

help: ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

venv: ## create .venv with dev extras
	$(PY_BOOT) -m venv .venv
	$(VENV_BIN)/python -m pip install -q -e ".[dev]"

lint: ## ruff + data-contract dictionary drift check
	$(VENV_BIN)/ruff check .
	$(VENV_BIN)/python -m ledgerflow.contracts --check

test: ## unit tests (no stack needed)
	$(VENV_BIN)/python -m pytest -m "not integration"

dictionary: ## regenerate the data dictionary
	$(VENV_BIN)/python -m ledgerflow.contracts

up: ## start the core lakehouse stack
	@test -f .env || cp .env.example .env
	$(COMPOSE) up -d --wait

down: ## stop the stack (keeps volumes)
	$(COMPOSE) down

smoke: ## Trino/Iceberg round-trip smoke test
	$(VENV_BIN)/python scripts/smoke_lakehouse.py

dbt-venv: ## create .venv-dbt with pinned dbt
	$(PY_BOOT) -m venv .venv-dbt
	$(DBT_BIN)/python -m pip install -q -r dbt/requirements-dbt.txt

dbt-parse: ## parse the dbt project (no warehouse needed)
	cd dbt && ../$(DBT_BIN)/dbt parse --profiles-dir .

check: lint test ## lint + test
