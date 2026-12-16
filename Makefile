.DEFAULT_GOAL := help
.PHONY: help install hooks lint format typecheck test test-unit test-db-up test-db-down audit check up down run migrate api-key seed

# Disposable integration-test database (docker-compose.test.yml). Never the dev database.
TEST_DB_PORT ?= 55433
TEST_COMPOSE = docker compose -f docker-compose.test.yml -p weather-test
TEST_DATABASE_URL = postgresql+asyncpg://weather:test-only-not-a-secret@127.0.0.1:$(TEST_DB_PORT)/weather_test

help: ## Show targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

install: ## Create the venv from the lockfile (never re-resolves)
	uv sync --locked

hooks: install ## Install git hooks (blocks commits to main, scans for secrets)
	uv run --locked pre-commit install

lint: ## Ruff lint + format check
	uv run --locked ruff check .
	uv run --locked ruff format --check .

format: ## Auto-fix lint and formatting
	uv run --locked ruff check --fix .
	uv run --locked ruff format .

typecheck: ## mypy --strict
	uv run --locked mypy src tests

test: test-db-up ## All tests + coverage gate, against a disposable Postgres (needs Docker)
	WEATHER_TEST_DATABASE_URL=$(TEST_DATABASE_URL) uv run --locked pytest

test-unit: ## Unit tests only (no Docker, no coverage gate)
	uv run --locked pytest tests/unit --no-cov

test-db-up: ## Start the disposable test database (in-memory, loopback only)
	POSTGRES_TEST_HOST_PORT=$(TEST_DB_PORT) $(TEST_COMPOSE) up -d --wait

test-db-down: ## Stop the test database (its data is discarded)
	$(TEST_COMPOSE) down

audit: ## Known-vulnerability scan of locked dependencies
	uv export --locked --no-emit-project --format requirements-txt > .audit-requirements.txt
	uv run --locked pip-audit --strict --require-hashes --disable-pip -r .audit-requirements.txt
	rm -f .audit-requirements.txt

check: lint typecheck test ## Everything CI's lint/typecheck/test jobs run

up: ## Start API + Postgres in Docker
	docker compose up --build -d

down: ## Stop containers
	docker compose down

migrate: ## Apply DB migrations (uses WEATHER_DATABASE_URL)
	uv run --locked python -m weather_api.db.migrate

api-key: ## Mint an API key: make api-key ID=gateway SCOPES=ingest,read
	@test -n "$(ID)" -a -n "$(SCOPES)" || { echo "usage: make api-key ID=<name> SCOPES=ingest,read"; exit 2; }
	@uv run --locked python -m weather_api.security.api_keys --id "$(ID)" --scopes "$(SCOPES)"

seed: ## Load ~30 days of demo data via the API: WEATHER_SEED_API_KEY=wxk_... make seed
	@uv run --locked python -m weather_api.tools.seed --url "$(or $(SEED_URL),http://127.0.0.1:$(or $(API_HOST_PORT),8000))"

run: ## Run the API locally with reload (uses WEATHER_DATABASE_URL)
	uv run --locked uvicorn --factory weather_api.main:create_app --reload
