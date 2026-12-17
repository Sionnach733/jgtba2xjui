# Requirements

A service receives weather data (temperature, humidity, wind speed, …) from sensors. This proof of concept covers **ingesting metric readings** and **querying aggregate statistics** over them through a REST API.

## Functional requirements

| ID | Requirement |
|---|---|
| **FR1** | **Sensors.** `POST /api/v1/sensors` registers a sensor (`id` 1–64 chars `[A-Za-z0-9_-]`, `name`, optional `latitude`/`longitude`). `GET /api/v1/sensors` and `GET /api/v1/sensors/{id}` return them. Duplicate id → 409. |
| **FR2** | **Ingest.** `POST /api/v1/sensors/{id}/readings` accepts `{"recorded_at": "<ISO-8601, optional>", "metrics": {"temperature": 21.4, "humidity": 61}}`. `recorded_at` defaults to server time (UTC), must include a timezone, and must not be more than 5 minutes in the future. Unknown sensor → 404. Response 201 with the stored readings. |
| **FR2b** | **Batch ingest.** `POST /api/v1/sensors/{id}/readings:batch` accepts `{"readings": [...]}` with 1–500 items; all or nothing (one transaction). |
| **FR3** | **Idempotency.** One value per `(sensor_id, metric, recorded_at)`. Re-sending the same reading upserts (last write wins), so a sensor retrying after a timeout never creates duplicates. |
| **FR4** | **Query.** `GET /api/v1/metrics/stats?sensor_ids=s1,s2&metrics=temperature,humidity&statistic=avg&from=…&to=…`. `sensor_ids` omitted → all sensors, ordered by id (at most 50, the same cap as an explicit list; more → 422 asking for `sensor_ids`). `metrics` required (1–10). `statistic` ∈ `min, max, sum, avg` (default `avg`). |
| **FR5** | **Date range.** Both `from` and `to` given → require `1 day ≤ to − from ≤ 31 days`, else 422. The range is half-open `[from, to)` and may end in the future, so calendar ranges like "today" (`[today 00:00, tomorrow 00:00)`) work. Only one given → 422. Neither given → **latest data**: the most recent reading per sensor per metric (ADR-0002). |
| **FR6** | **Response shape.** Grouped per sensor: `{"query": {…resolved query…}, "results": [{"sensor_id": "s1", "metrics": {"temperature": {"statistic": "avg", "value": 20.1, "count": 168}}}]}`. Requested sensor/metric with no data in range → `value: null, count: 0` (not an error). Unknown sensor id in `sensor_ids` → 404 listing the unknown ids. |
| **FR7** | **Metric allowlist with physical bounds.** `temperature` −90..60 °C, `humidity` 0..100 %, `wind_speed` 0..120 m/s, `pressure` 850..1100 hPa, `precipitation` 0..500 mm. Unknown metric, NaN/Infinity or out-of-range value → 422. |
| **FR8** | **Health.** `GET /healthz` (process alive), `GET /readyz` (database reachable; 503 otherwise). |
| **FR9** | **List readings.** `GET /api/v1/sensors/{id}/readings` (unknown sensor → 404) and `GET /api/v1/readings` (optional `sensor_ids`, ≤ 50; unknown ids → 404 listing them; omitted → every sensor, at most 50, like FR4) return raw readings in `[from, to)`. The range is required, more than 0 and at most 31 days; `metrics` (1–10) is optional. Items are grouped by instant, `{sensor_id, recorded_at, metrics: {…}}`, newest first. Keyset pagination: `limit` 1–1000 (default 100) and an opaque `cursor`; the response carries `next_cursor` (null on the last page). A malformed cursor → 422. See ADR-0006. |

### Worked example
*"Give me the average temperature and humidity for sensor 1 in the last week"* →
`GET /api/v1/metrics/stats?sensor_ids=1&metrics=temperature,humidity&statistic=avg&from=2026-12-08T00:00:00Z&to=2026-12-15T00:00:00Z`

## Non-functional requirements

| ID | Requirement |
|---|---|
| **NFR1 Validation** | Pydantic v2 models at every boundary, `extra="forbid"`; list lengths bounded (≤ 50 sensor ids, ≤ 10 metrics, ≤ 500 batch readings, ≤ 1000 listed readings per page); request body ≤ 256 KiB. |
| **NFR2 Errors** | All errors are RFC 9457 `application/problem+json` (`type`, `title`, `status`, `detail`, `errors[]` for validation). One global handler; unexpected errors → generic 500 with a request id, never a stack trace or SQL. |
| **NFR3 Persistence** | PostgreSQL 17 via SQLAlchemy 2 async + asyncpg; schema managed only by Alembic migrations. Narrow `readings` table (ADR-0003). Aggregation in SQL. |
| **NFR4 Security** | API-key auth with `ingest` and `read` scopes, rate limiting, security headers, least-privilege DB user, non-root read-only container. See `docs/security.md`. |
| **NFR5 Observability** | Structured JSON logs with request id, method, path, status, latency. Never log API keys or request bodies. |
| **NFR6 Quality** | `ruff`, `mypy --strict`, unit + integration tests, coverage ≥ 85 %, all enforced in CI on every PR. |
| **NFR7 Docs** | README (run, test, design, trade-offs, incomplete parts); OpenAPI at `/docs` (disabled in production); ADRs for decisions. |

## Out of scope
UI; multi-tenancy; data retention/downsampling; streaming ingestion (Kafka/SQS); cloud deployment; sensor update/delete; per-sensor time zones.

## Open questions (answered with assumptions until clarified)
1. **"If not specified, the latest data should be queried."** Assumed: the most recent reading per sensor per metric. Alternative: the last 24 hours. See ADR-0002.
2. **Per-sensor vs. across-sensor aggregation.** Assumed per sensor. A `group_by=none` option to aggregate across all selected sensors is a stretch goal.
3. **"Between one day and a month."** Assumed inclusive bounds, with a month = 31 days.
4. **Sensor ids.** Assumed opaque strings registered up front, rather than auto-created on first reading.
