.DEFAULT_GOAL := help
.PHONY: help install hooks lint format typecheck test test-unit audit check up down run migrate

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

test: ## All tests + coverage gate (integration tests need WEATHER_DATABASE_URL, e.g. `make up`)
	uv run --locked pytest

test-unit: ## Unit tests only
	uv run --locked pytest tests/unit --no-cov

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

run: ## Run the API locally with reload (uses WEATHER_DATABASE_URL)
	uv run --locked uvicorn --factory weather_api.main:create_app --reload
