# ADR-0002: Meaning of "latest data" when no date range is given

**Status:** accepted (pending clarification) · **Date:** 2026-12-15

## Context
The brief says the date range is "between one day and a month, if not specified, the latest data should be queried." That can mean:
1. the single most recent reading per sensor per metric, or
2. a default window such as the last 24 hours.

## Decision
Option 1: with no `from`/`to`, return the most recent reading for each requested sensor/metric. The `statistic` is applied to that one value (so min = max = sum = avg = the value, `count` = 1). The response echoes `"mode": "latest"` and the reading's `recorded_at`.

## Rationale
- "Latest data" reads most naturally as "the current value": the dashboard use case.
- A default window would duplicate behaviour the client can already request explicitly.
- A sensor that has been silent for days still returns its last known value, and the `recorded_at` tells the client how stale it is.

## Consequences
- Implemented with `DISTINCT ON (sensor_id, metric) … ORDER BY recorded_at DESC`, backed by the `(sensor_id, metric, recorded_at)` index.
- If the reviewers meant option 2, the change is local to the query service: default `from = now - 1 day`.
