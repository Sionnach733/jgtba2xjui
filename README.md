# Weather Sensor Metrics API

A REST API that ingests weather readings (temperature, humidity, wind speed, …) from sensors and answers aggregate queries: **min / max / sum / avg** of chosen metrics over one or more sensors and a date range.

> **Status:** in progress. Built iteratively from a GitHub Issues backlog (milestones *Iteration 1–4*). Iteration 0 (foundations, CI, security tooling) is done; see [Progress](#progress).

## Quick start

Prerequisites: [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env          # local-only settings
make install                  # create .venv from uv.lock
make hooks                    # git hooks: block commits to main, secret scan, lint
make check                    # lint + mypy --strict + tests
make up                       # Postgres → migrations → API → http://127.0.0.1:8000/docs
```

**Database roles:** the API never connects as a superuser. On first start the database creates `weather_migrator` (owns the schema; the `migrate` service runs Alembic as it) and `weather_app` (the API: read/insert/update rows only). Set `POSTGRES_MIGRATOR_PASSWORD` and `POSTGRES_APP_PASSWORD` in `.env`. The roles are created only when the volume is first initialised: on an existing volume run `docker compose down -v` once (this deletes local data). For `make run` on the host, point `WEATHER_DATABASE_URL` in `.env` at `weather_app`. `make migrate` may use `weather_migrator` or the superuser: migrations always switch to `weather_migrator`, so it owns every object and the API role keeps its grants.

`make test` starts a disposable, in-memory Postgres (`docker-compose.test.yml`, port 55433;
override with `make test TEST_DB_PORT=...`) and runs unit + integration tests against it.
It never uses the dev database: tests read `WEATHER_TEST_DATABASE_URL`, not the app's
`WEATHER_DATABASE_URL`, and refuse to run unless the database name ends in `_test`.
`make test-unit` needs no Docker. `make test-db-down` stops the test database.

If port 5432 is taken by a local Postgres, set `POSTGRES_HOST_PORT` (e.g. 55432, and the same
port in `WEATHER_DATABASE_URL`) in `.env` before `make up`. Avoid 55433, used by the test database.

## API

| Method | Path | Scope | Purpose |
|---|---|---|---|
| `GET` | `/healthz` | none | Liveness |
| `GET` | `/readyz` | none | Readiness (DB reachable; 503 problem+json otherwise) |
| `POST` | `/api/v1/sensors` | `ingest` | Register a sensor |
| `GET` | `/api/v1/sensors`, `/api/v1/sensors/{id}` | `read` | List / get sensors |
| `POST` | `/api/v1/sensors/{id}/readings` | `ingest` | Submit metric values (idempotent per sensor, metric and instant) |
| `POST` | `/api/v1/sensors/{id}/readings:batch` | `ingest` | Submit 1–500 readings at once, all or nothing |
| `GET` | `/api/v1/metrics/stats` | `read` | min/max/sum/avg per sensor and metric over `[from, to)` (1–31 days); omit `sensor_ids` for all sensors; omit `from`/`to` for the latest values |

### Authentication

Every `/api/v1` request needs an `X-API-Key` header. Keys carry scopes: `ingest` for writes,
`read` for reads. Missing/invalid key → 401; valid key without the scope → 403. Only SHA-256
hashes are configured, never the keys themselves ([ADR-0004](docs/adr/0004-api-key-auth.md)).

```bash
make api-key ID=local SCOPES=ingest,read
# API key = wxk_...                       -> give to the client (export KEY=wxk_...)
# WEATHER_API_KEYS entry = local:<hash>:ingest+read   -> put in .env, then `make up`
```
Several entries can be configured (comma-separated) for rotation or per-client keys.

### Try it in five minutes

```bash
make api-key ID=demo SCOPES=ingest,read     # put the printed entry in .env as WEATHER_API_KEYS
make up                                      # (re)start with the key configured
export KEY=wxk_...                           # the printed key
WEATHER_SEED_API_KEY=$KEY make seed          # 3 sensors x 30 days of hourly readings, via the API
```

The seeded sensors are `dublin-01`, `galway-01` and `cork-01`. Every request below is also in [`examples/requests.http`](examples/requests.http) (VS Code REST Client / JetBrains), along with the error cases.

The brief's example, *"average temperature and humidity for sensor 1 in the last week"*:

```bash
curl -sG http://127.0.0.1:8000/api/v1/metrics/stats -H "X-API-Key: $KEY" \
  --data-urlencode "sensor_ids=dublin-01" --data-urlencode "metrics=temperature,humidity" \
  --data-urlencode "statistic=avg" \
  --data-urlencode "from=$(date -u -v-7d +%Y-%m-%dT00:00:00Z 2>/dev/null || date -u -d '7 days ago' +%Y-%m-%dT00:00:00Z)" \
  --data-urlencode "to=$(date -u +%Y-%m-%dT00:00:00Z)"
```

More:

```bash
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

Full spec: [docs/requirements.md](docs/requirements.md).

### Limits and headers
Request bodies are capped at 256 KiB (`WEATHER_MAX_REQUEST_BODY_BYTES`) and refused with 413 before parsing. Every response carries strict security headers (`nosniff`, `no-store`, `no-referrer`, a deny-all CSP). There is no CORS by design (see [docs/security.md](docs/security.md)).

### Rate limits
Per API key and scope: 600 reads and 300 ingest requests per minute (bursts up to that size). Failed authentication is limited to 60 per minute per client IP. Over the limit: 429 problem+json with `Retry-After`. Configurable via `WEATHER_RATE_LIMIT_*`; limits are per instance ([ADR-0005](docs/adr/0005-rate-limiting.md)).

### Logs
JSON on stdout, one object per line, at `WEATHER_LOG_LEVEL`. Each request produces one access line with `request_id`, `key_id`, `method`, `path`, `status` and `duration_ms`. Query strings, bodies, headers, client IPs and API keys are never logged; database errors hide statement parameters; logged paths are capped at 512 characters. Health probes log at DEBUG.

### Errors

Every error, including validation, unknown routes and unexpected failures, is an
[RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) `application/problem+json` body. Every
response carries an `X-Request-ID` header (a UUID you send is echoed; otherwise one is generated).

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
Errors give the location (`loc`) and a message, never the rejected value itself; messages are
capped at 200 characters, since a few validator messages quote a fragment of the input. Unknown
body keys appear in `loc` (truncated to 64 characters). 500s carry only the request id to quote.

## Design

- **FastAPI + Pydantic v2**: validation and OpenAPI come from the type hints. [ADR-0001](docs/adr/0001-stack.md)
- **PostgreSQL, narrow readings table**: one row per `(sensor, metric, recorded_at)`, aggregated in SQL, with idempotent upserts. [ADR-0003](docs/adr/0003-reading-storage-model.md)
- **"Latest data"** when no range is given = the most recent reading per sensor/metric. [ADR-0002](docs/adr/0002-latest-data-semantics.md)
- **Errors** as RFC 9457 problem+json; no internals leak.

## Security

See [docs/security.md](docs/security.md): threat model, supply-chain controls (SHA-pinned actions, hash-locked deps with a 7-day cooldown, CodeQL, zizmor, pip-audit, Trivy, gitleaks), repository rules, and guardrails for AI coding agents.

## How this repo is built

- `main` is protected by a ruleset: PRs only, all CI checks must pass, linear history, no force pushes, no bypass (admins included).
- Each backlog issue is delivered as one small PR. AI agents may draft PRs (see `CLAUDE.md` and `.claude/skills/next-story`), but **every PR is reviewed and merged by the human owner**.

### CI checks (all required)
| Check | Runs |
|---|---|
| `lint` | ruff (incl. bandit rules), ruff format, actionlint, zizmor, hadolint |
| `typecheck` | mypy `--strict` |
| `test` | pytest unit + integration against Postgres, coverage ≥ 85 % |
| `security` | gitleaks (full history), pip-audit, naming hygiene |
| `docker` | image build, Trivy scan, smoke test as a read-only non-root container |
| `CodeQL` | security-extended queries |
| `dependency-review` | blocks vulnerable or copyleft dependencies |

## Dependencies

| Package | Why |
|---|---|
| fastapi | HTTP framework, OpenAPI generation |
| pydantic / pydantic-settings | Validation; typed config from env |
| uvicorn | ASGI server |
| sqlalchemy[asyncio] | Typed SQL construction (bound parameters only), async sessions, pooling |
| asyncpg | Fast native async PostgreSQL driver (no blocking the event loop) |
| alembic | Versioned schema migrations, from the same models |
| *dev:* pytest (+ anyio plugin), pytest-cov, httpx2, ruff, mypy, pip-audit, pre-commit | Tests, lint, types, CVE audit, git hooks |

## Progress
- [x] Iteration 0: foundations, CI, security tooling, backlog
- [ ] Iteration 1: ingest
- [ ] Iteration 2: query
- [ ] Iteration 3: hardening
- [ ] Iteration 4: polish

## Not done / next steps
To be completed at the end of the challenge.
