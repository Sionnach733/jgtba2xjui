# Weather Sensor Metrics API

A REST API that ingests weather readings (temperature, humidity, wind speed, pressure, precipitation) from sensors and answers aggregate queries: **min / max / sum / avg** of chosen metrics, for one or more sensors, over a date range or for the latest data.

> **Status:** feature-complete proof of concept. Every backlog story is delivered except one stretch goal, cross-sensor aggregation ([#19](https://github.com/Sionnach733/jgtba2xjui/issues/19)). See [Progress](#progress) and [Not done / next steps](#not-done--next-steps).

**Contents:** [Quick start](#quick-start) · [API](#api) · [Design and trade-offs](#design-and-trade-offs) · [Assumptions](#assumptions) · [Security](#security) · [Development](#development) · [Dependencies](#dependencies) · [Progress](#progress) · [Not done / next steps](#not-done--next-steps)

## Quick start

Prerequisites: [uv](https://docs.astral.sh/uv/), Docker with Compose v2, `make` and `curl`. Ports 5432 and 8000 must be free (see [Ports](#ports) otherwise).

```bash
git clone https://github.com/Sionnach733/jgtba2xjui.git && cd jgtba2xjui
cp .env.example .env                       # then replace every change-me password
make install                               # .venv from uv.lock (never re-resolves)
make api-key ID=demo SCOPES=ingest,read    # prints a key and a WEATHER_API_KEYS entry
#   put the printed entry in .env as WEATHER_API_KEYS=..., keep the key for the next step
make up                                    # Postgres -> migrations -> API on 127.0.0.1:8000
export KEY=wxk_...                         # the key make api-key printed
WEATHER_SEED_API_KEY=$KEY make seed        # 3 sensors x 30 days of hourly readings, via the API
```

Then ask the brief's question, *"average temperature and humidity for sensor 1 in the last week"*:

```bash
curl -sG http://127.0.0.1:8000/api/v1/metrics/stats -H "X-API-Key: $KEY" \
  --data-urlencode "sensor_ids=dublin-01" --data-urlencode "metrics=temperature,humidity" \
  --data-urlencode "statistic=avg" \
  --data-urlencode "from=$(date -u -v-7d +%Y-%m-%dT00:00:00Z 2>/dev/null || date -u -d '7 days ago' +%Y-%m-%dT00:00:00Z)" \
  --data-urlencode "to=$(date -u +%Y-%m-%dT00:00:00Z)"
```

```json
{
  "query": {"mode": "range", "sensor_ids": ["dublin-01"], "metrics": ["temperature", "humidity"],
            "statistic": "avg", "from": "2026-12-10T00:00:00Z", "to": "2026-12-17T00:00:00Z"},
  "results": [{"sensor_id": "dublin-01", "metrics": {
    "temperature": {"statistic": "avg", "value": 5.79125, "count": 168},
    "humidity": {"statistic": "avg", "value": 80.17910714285712, "count": 168}}}]
}
```

Interactive API docs: <http://127.0.0.1:8000/docs> (OpenAPI schema at `/openapi.json`). Run the checks with `make hooks` (git hooks, once) and `make check` (lint, types and the full test suite against a throwaway database). `make down` stops the stack.

### Ports
If 5432 or 8000 is taken, set `POSTGRES_HOST_PORT` / `API_HOST_PORT` in `.env` (for example 55432 / 8080) before `make up`, and use the same database port in `WEATHER_DATABASE_URL`. Avoid 55433, which `make test` uses for its throwaway database.

Only Docker Compose reads `.env`; `make` and `curl` don't. With another API port, export it in your shell as well (`export API_HOST_PORT=8080`, which `make seed` follows, or `SEED_URL=http://127.0.0.1:8080 make seed`) and change `8000` in the curl examples.

### Database roles
The API never connects as a superuser. On first start the database creates `weather_migrator` (owns the schema; the one-off `migrate` container runs Alembic as it) and `weather_app` (the API: SELECT, INSERT and UPDATE only). Their passwords come from `.env`, and are applied only when the volume is first initialised: after changing them, run `docker compose down -v` once (this deletes local data). For `make run` (the API on the host, with reload), `WEATHER_DATABASE_URL` in `.env` points at `weather_app`. `make migrate` on the host needs the migrator role instead, so override the URL for that command: `WEATHER_DATABASE_URL=postgresql+asyncpg://weather_migrator:<password>@127.0.0.1:5432/weather make migrate`. `make up` doesn't need this: its `migrate` container already connects as `weather_migrator`.

## API

Interactive docs and the OpenAPI schema are served at `/docs` and `/openapi.json` (turn them off with `WEATHER_DOCS_ENABLED=false`, in `.env` for `make up`). Full spec with requirement IDs: [docs/requirements.md](docs/requirements.md).

| Method | Path | Scope | Purpose |
|---|---|---|---|
| `GET` | `/healthz` | none | Liveness: the process is up |
| `GET` | `/readyz` | none | Readiness: the database answers (503 problem+json otherwise; cached 1 s) |
| `POST` | `/api/v1/sensors` | `ingest` | Register a sensor (201 + `Location`; duplicate id → 409) |
| `GET` | `/api/v1/sensors` | `read` | List sensors by id (`limit` ≤ 100, `offset` ≤ 10 000) |
| `GET` | `/api/v1/sensors/{sensor_id}` | `read` | Get one sensor (404 if unknown) |
| `POST` | `/api/v1/sensors/{sensor_id}/readings` | `ingest` | Submit one reading: several metric values at one instant (`recorded_at` defaults to now) |
| `POST` | `/api/v1/sensors/{sensor_id}/readings:batch` | `ingest` | Submit 1–500 readings in one transaction, all or nothing |
| `GET` | `/api/v1/sensors/{sensor_id}/readings` | `read` | List a sensor's readings in a time range, newest first (404 if unknown) |
| `GET` | `/api/v1/readings` | `read` | List readings across sensors in a time range, newest first |
| `GET` | `/api/v1/metrics/stats` | `read` | min / max / sum / avg per sensor and metric |

**Metrics and their accepted ranges:** `temperature` −90..60 °C, `humidity` 0..100 %, `wind_speed` 0..120 m/s, `pressure` 850..1100 hPa, `precipitation` 0..500 mm. Anything else, NaN or out of range → 422.

**Ingest is idempotent:** there is one value per sensor, metric and instant, so a sensor retrying after a timeout overwrites instead of duplicating (last write wins). `recorded_at` must carry a time zone, is stored in UTC, and must lie between 2000-01-01 and 5 minutes in the future.

**Statistics query** (`GET /api/v1/metrics/stats`):

| Parameter | Meaning |
|---|---|
| `sensor_ids` | Comma-separated or repeated, up to 50. Omit for all sensors (ordered by id; more than 50 → 422 asking for `sensor_ids`). Unknown ids → 404 listing them. |
| `metrics` | Required, 1–10 metric names. |
| `statistic` | `min`, `max`, `sum` or `avg` (default `avg`), applied to every requested metric. |
| `from`, `to` | ISO 8601 with an offset, both or neither. The range is half-open `[from, to)`, 1 to 31 days long, and may end in the future (so "today" is `[today, tomorrow)`). **Neither:** the latest reading per sensor and metric, with its `recorded_at`. |

Results are grouped per sensor. A sensor or metric with no data in the range returns `"value": null, "count": 0` rather than an error.

**Listing readings** (`GET /api/v1/readings` and `GET /api/v1/sensors/{sensor_id}/readings`) returns the raw values, one item per sensor per instant, newest first ([ADR-0006](docs/adr/0006-listing-readings.md)):

| Parameter | Meaning |
|---|---|
| `from`, `to` | Required, as above; the range must be more than 0 and at most 31 days. |
| `sensor_ids` | `/readings` only: up to 50 ids. Omit for every sensor (at most 50, as for statistics; more → 422 asking for `sensor_ids`). Unknown ids → 404 listing them. |
| `metrics` | Optional, 1–10 names; omit for every stored metric. |
| `limit`, `cursor` | Page size 1–1000 (default 100). Pass the response's `next_cursor` as `cursor` for the next page; it is `null` on the last page. A malformed cursor → 422. |

```json
{
  "query": {"sensor_ids": ["dublin-01"], "metrics": "all", "from": "2026-12-16T00:00:00Z",
            "to": "2026-12-17T00:00:00Z", "limit": 2},
  "items": [
    {"sensor_id": "dublin-01", "recorded_at": "2026-12-16T23:00:00Z",
     "metrics": {"humidity": 90.18, "precipitation": 0.0, "pressure": 1014.1, "temperature": 3.05, "wind_speed": 8.97}},
    {"sensor_id": "dublin-01", "recorded_at": "2026-12-16T22:00:00Z",
     "metrics": {"humidity": 78.56, "precipitation": 0.0, "pressure": 1014.3, "temperature": 4.26, "wind_speed": 7.18}}
  ],
  "next_cursor": "eyJhdCI6IjIwMjYtMTItMTZUMjI6MDA6MDArMDA6MDAiLCJzZW5zb3JfaWQiOiJkdWJsaW4tMDEifQ"
}
```

More examples, also in [`examples/requests.http`](examples/requests.http) (VS Code REST Client / JetBrains) together with every error case:

```bash
# The last day of one sensor's readings, 24 per page; repeat with &cursor=<next_cursor>
curl -sG http://127.0.0.1:8000/api/v1/sensors/dublin-01/readings -H "X-API-Key: $KEY" \
  --data-urlencode "from=$(date -u -v-1d +%Y-%m-%dT%H:00:00Z 2>/dev/null || date -u -d '1 day ago' +%Y-%m-%dT%H:00:00Z)" \
  --data-urlencode "to=$(date -u +%Y-%m-%dT%H:00:00Z)" --data-urlencode "limit=24"

# Latest values for two sensors (no from/to)
curl -sG http://127.0.0.1:8000/api/v1/metrics/stats -H "X-API-Key: $KEY" \
  --data-urlencode "sensor_ids=dublin-01,galway-01" --data-urlencode "metrics=temperature,pressure"

# Register a sensor and submit a reading
curl -s http://127.0.0.1:8000/api/v1/sensors -H "X-API-Key: $KEY" -H 'content-type: application/json' \
  -d '{"id": "kerry-01", "name": "Kerry Head"}'
curl -s http://127.0.0.1:8000/api/v1/sensors/kerry-01/readings -H "X-API-Key: $KEY" \
  -H 'content-type: application/json' -d '{"metrics": {"temperature": 7.4, "humidity": 88}}'

# Errors are problem+json: unknown metric and out-of-range value -> 422 naming each field
curl -s http://127.0.0.1:8000/api/v1/sensors/kerry-01/readings -H "X-API-Key: $KEY" \
  -H 'content-type: application/json' -d '{"metrics": {"temperature": 99, "mood": 3}}'
```

### Authentication
Every `/api/v1` request needs an `X-API-Key` header. Keys carry scopes: `ingest` for writes, `read` for reads. Missing or invalid key → 401; valid key without the scope → 403. The server is configured with SHA-256 hashes only, never the keys themselves ([ADR-0004](docs/adr/0004-api-key-auth.md)):

```bash
make api-key ID=local SCOPES=ingest,read
# API key = wxk_...                                   -> give to the client
# WEATHER_API_KEYS entry = local:<hash>:ingest+read   -> put in .env, then `make up`
```
Several comma-separated entries can be configured, for rotation or one key per client. Keep raw keys out of `.env`: it is server configuration and holds hashes only.

### Errors
Every error, including validation failures, unknown routes and unexpected failures, is an [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) `application/problem+json` body, and every response carries an `X-Request-ID` (a UUID you send is echoed; otherwise one is generated).

```json
{
  "type": "urn:weather-api:problem:validation",
  "title": "Unprocessable Content",
  "status": 422,
  "detail": "The request is invalid. See 'errors' for details.",
  "instance": "urn:uuid:3f0e8c4a-6a2b-4c55-9b1e-0d2f6c1a7e90",
  "errors": [{"loc": ["body", "metrics", "temperature"], "msg": "Input should be less than or equal to 60"}]
}
```
Errors give the location and a message, never the rejected value, stack traces or SQL; messages are capped at 200 characters. A 500 carries only the request id to quote.

### Limits, rate limits and logs
- **Bodies** are capped at 256 KiB (413 before parsing, chunked uploads included). Responses carry strict security headers (`nosniff`, `no-store`, `no-referrer`, a deny-all CSP); there is no CORS by design.
- **Rate limits** per API key and scope: 600 reads and 300 ingest requests per minute, with bursts up to that size. Failed authentication is limited to 60 per minute per client IP. Over the limit → 429 with `Retry-After`. Limits are per process ([ADR-0005](docs/adr/0005-rate-limiting.md)) and configurable with `WEATHER_RATE_LIMIT_*`.
- **Logs** are JSON on stdout, one access line per request with `request_id`, `key_id`, `method`, `path`, `status` and `duration_ms`. Query strings, bodies, headers, client IPs and API keys are never logged; database errors hide statement parameters.

## Design and trade-offs

```
api/           routers and request/response schemas (Pydantic); auth, limits, headers, logs as middleware
services/      business rules: sensor exists, range rules, "all sensors", latest vs range
repositories/  SQL through SQLAlchemy expressions only; aggregation in GROUP BY
domain/        metric registry, value types, no I/O
db/            engine, models, Alembic migrations, database roles
```

| Decision | Chosen | Rejected, and why |
|---|---|---|
| Stack ([ADR-0001](docs/adr/0001-stack.md)) | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2 async, PostgreSQL 17 | SQLite: no concurrent writers, weak time types, and tests would not match production. Raw SQL strings: injection risk and no type checking. |
| Storage ([ADR-0003](docs/adr/0003-reading-storage-model.md)) | Narrow table, one row per `(sensor, metric, recorded_at)`, unique key + composite index | Wide table (a column per metric): a schema migration for every new metric and sparse rows. JSONB: no per-metric CHECK constraints, slower aggregates. Cost: more rows, solved at scale by partitioning (see next steps). |
| Aggregation | In SQL (`GROUP BY sensor_id, metric`, an index range scan) | Loading rows into Python: memory grows with the range. |
| "Latest data" ([ADR-0002](docs/adr/0002-latest-data-semantics.md)) | Most recent reading per sensor and metric, with its timestamp | "Last 24 hours": an arbitrary window that can be empty. Easy to switch if the brief means that. |
| Average | Mean of the readings in the range | Time-weighted mean: more correct for irregular sampling, but needs gap rules; the hourly seed data makes both equal. |
| Bounded queries | ≤ 50 sensors × ≤ 10 metrics × ≤ 31 days, 5 s statement timeout | Unbounded queries: one request could scan the whole table. |
| Idempotent ingest | Upsert, last write wins | Reject duplicates with 409: punishes retries, which are normal for sensors. |
| Listing readings ([ADR-0006](docs/adr/0006-listing-readings.md)) | Keyset cursor, newest first; one index probe per (sensor, metric), so a page reads at most `pairs × (limit+1)` rows | `OFFSET` paging: deep pages slow down and skip or repeat rows under concurrent ingest. Time-ordered indexes: a selective filter reads the whole range. |
| Auth ([ADR-0004](docs/adr/0004-api-key-auth.md)) | Static API keys with scopes, hashed at rest | OAuth2/JWT: needs an identity provider, out of scope for a PoC; the scope model maps onto it later. |
| Rate limiting ([ADR-0005](docs/adr/0005-rate-limiting.md)) | In-process token buckets | Redis or a gateway: correct across instances, but another service to run; documented as the next step. |
| Errors | RFC 9457 problem+json from one handler | Framework defaults: inconsistent shapes and can leak internals. |

## Assumptions

The brief leaves a few points open; [docs/requirements.md](docs/requirements.md) records them as open questions. None has been confirmed yet, so each current answer is an assumption, chosen to be easy to change:

| Question | Current answer |
|---|---|
| "If not specified, the latest data should be queried." | The most recent reading per sensor and metric ([ADR-0002](docs/adr/0002-latest-data-semantics.md)). Alternative: the last 24 hours. |
| Aggregate per sensor or across sensors? | Per sensor. Across sensors (`group_by=none`) is the open stretch goal [#19](https://github.com/Sionnach733/jgtba2xjui/issues/19). |
| "Between one day and a month" | Inclusive, with a month = 31 days. Ranges are half-open `[from, to)` and may end in the future. |
| How do sensors come to exist? | Registered up front (`POST /api/v1/sensors`); readings for unknown sensors → 404 rather than auto-creating them. |
| Units | Fixed per metric (°C, %, m/s, hPa, mm); no unit conversion. |
| Duplicate readings | One value per sensor, metric and instant; last write wins. |
| "All sensors" | Capped at 50, the same as an explicit list, to bound query cost. |

## Security

Security is designed in from the first commit; [docs/security.md](docs/security.md) has the STRIDE threat model, supply-chain controls and AI-agent guardrails. In short:

- **Runtime:** scoped, hashed API keys; rate limits; body and query bounds; strict validation; problem+json without internals; security headers; least-privilege database roles; a non-root, read-only container with all capabilities dropped.
- **Supply chain:** hash-locked dependencies with a 7-day cooldown on new releases; GitHub Actions pinned to SHAs and images to digests; CodeQL, zizmor, pip-audit, Trivy, gitleaks and dependency review on every PR.
- **Repository:** `main` accepts only PRs with every check green; no force pushes and no bypass, admins included.

## Development

| Command | What it does |
|---|---|
| `make install` / `make hooks` | Create the venv from `uv.lock`; install git hooks (block commits to `main`, scan for secrets, lint, unit tests before push) |
| `make check` | What CI runs: lint, `mypy --strict`, all tests with the coverage gate |
| `make test-unit` | Unit tests only, no Docker |
| `make test` | Unit + integration tests against a disposable in-memory Postgres on port 55433 |
| `make format` | Auto-fix lint and formatting |
| `make up` / `make down` | Start / stop Postgres, migrations and the API in Docker |
| `make run` / `make migrate` | API with reload / migrations on the host (use `WEATHER_DATABASE_URL`; migrations need the `weather_migrator` URL, see [Database roles](#database-roles)) |
| `make api-key ID= SCOPES=` | Mint an API key |
| `make seed` | Load demo data through the API (`WEATHER_SEED_API_KEY`) |
| `make audit` | Known-vulnerability scan of the locked dependencies |

Tests never touch the dev database: they read `WEATHER_TEST_DATABASE_URL`, refuse a database whose name does not end in `_test`, and ignore `.env` and exported `WEATHER_*` variables.

### How this repo is built
Each backlog issue (GitHub Issues, milestones *Iteration 1–4*) is delivered as one small PR. AI agents may draft PRs ([CLAUDE.md](CLAUDE.md), [`.claude/skills/next-story`](.claude/skills/next-story/SKILL.md)) with a security review and a code review on each, but **every PR is reviewed and merged by the human owner**.

| CI check (all required) | Runs |
|---|---|
| `lint` | ruff (bandit rules included), ruff format, actionlint, zizmor, hadolint |
| `typecheck` | mypy `--strict` |
| `test` | pytest, unit + integration against Postgres, coverage ≥ 85 % |
| `security` | gitleaks (full history), pip-audit, naming hygiene |
| `docker` | image build, Trivy scan, smoke test as a read-only non-root container |
| `CodeQL` | security-extended queries (Python and Actions) |
| `dependency-review` | blocks vulnerable or copyleft dependencies |

## Dependencies

Runtime dependencies, each one deliberate (locked versions from `uv.lock`):

| Package | Locked | Why, and why not the alternative |
|---|---|---|
| `fastapi` | 0.165.2 | HTTP framework: validation and OpenAPI from type hints, async, dependency injection. Smaller than Django; more built in than bare Starlette. |
| `pydantic` | 2.14.4 | Input validation at every boundary (strict types, ranges, list lengths); FastAPI's model layer. |
| `pydantic-settings` | 2.16.4 | Typed configuration from environment variables, with secrets as `SecretStr`. |
| `uvicorn` | 0.56.0 | ASGI server; run with header-size, concurrency and keep-alive limits. |
| `sqlalchemy` | 2.1.10 | SQL built from typed expressions with bound parameters only, async sessions and pooling. |
| `asyncpg` | 0.32.0 | Async PostgreSQL driver, so database calls never block the event loop. |
| `alembic` | 1.20.1 | Versioned schema migrations from the same models. |

Notable transitive dependencies: `starlette` (FastAPI's core) and `greenlet` (SQLAlchemy's async bridge). Development only: pytest (with the anyio plugin), pytest-cov, httpx2 (test client), ruff, mypy, pip-audit and pre-commit. The demo seeder uses the standard library only.

## Progress

- [x] Iteration 0: foundations, CI, security tooling, backlog
- [x] Iteration 1: ingest (schema and migrations, sensors, readings, batch, idempotency, problem+json)
- [x] Iteration 2: query (statistics over a range, latest mode, all sensors)
- [x] Iteration 3: hardening (API keys, rate limits, body limits and headers, JSON logs, database roles)
- [x] Iteration 4: polish (seed data and examples, this README)
- [ ] Stretch: aggregate across sensors, `group_by=none` ([#19](https://github.com/Sionnach733/jgtba2xjui/issues/19))
- [x] Iteration 5: read API (list readings per sensor and across sensors, [#42](https://github.com/Sionnach733/jgtba2xjui/issues/42))

## Not done / next steps

What a production version would add, roughly in order of value:

1. **Scale the time series.** Partition `readings` by time (TimescaleDB hypertables or native partitioning) and add **continuous aggregates** (hourly and daily rollups), so month-long queries read rollups instead of raw rows. Add retention and downsampling.
2. **Asynchronous ingestion.** Accept readings onto a queue (SQS or Kafka) and write them from idempotent consumers, so bursts from many sensors don't hit the database directly. The upsert key already makes redelivery safe.
3. **Identity.** Replace static keys with OAuth2 client credentials (JWTs from an identity provider), and bind ingest credentials to the sensors they may write: today any `ingest` key can write to any sensor. Add key rotation and expiry.
4. **Distributed rate limiting** in Redis or an API gateway; the current limits are per process.
5. **Deployment to AWS.** ECS Fargate behind an ALB (with TLS and WAF), RDS for PostgreSQL, Secrets Manager, infrastructure as code (Terraform or CDK), and GitHub Actions deploying through OIDC with no stored credentials.
6. **Observability.** OpenTelemetry traces and metrics (request rate, latency, ingest lag) alongside the JSON logs.
7. **Richer queries.** Cross-sensor aggregation ([#19](https://github.com/Sionnach733/jgtba2xjui/issues/19)), time buckets (per day or hour), percentiles, and time-weighted averages.
8. **Smaller gaps.** Sensor update and delete; keyset pagination instead of `offset`; OpenAPI docs off by default in production (today they need `WEATHER_DOCS_ENABLED=false`); load tests to size the pool and limits.
