# ADR-0001: Python, FastAPI and PostgreSQL

**Status:** accepted · **Date:** 2026-12-15

## Context
The brief prefers Java, TS or Python, asks for a REST API with persistence, validation and tests, and frames the result as a few-hours proof of concept.

## Decision
- **Python 3.13 + FastAPI.** Declarative validation via Pydantic, OpenAPI generated from the code, async I/O, very little boilerplate. Python 3.13 rather than 3.14/3.15 for mature wheels and base images.
- **PostgreSQL 17**, not SQLite. Real concurrent writes, `timestamptz`, good aggregate performance with a composite index, and the same engine in tests (service container) as at runtime.
- **SQLAlchemy 2 (async) + asyncpg + Alembic.** Typed query construction (no string SQL), migrations as code.
- **uv** for dependency management. Fast, a hash-pinned lockfile, and a resolver cooldown (`exclude-newer = "7 days"`).

## Consequences
- Reviewers need Docker to run the full stack; unit tests run without it.
- An ORM layer adds a dependency, but buys typed SQL and injection safety.
- Alternatives considered: Spring Boot (heavier for a PoC), SQLite (simpler to run but unrealistic), TimescaleDB (great for time series, but an extra component to justify at this scale; it remains the natural next step, see README).
