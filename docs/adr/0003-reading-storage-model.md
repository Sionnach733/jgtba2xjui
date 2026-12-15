# ADR-0003: Narrow (long) storage model for readings

**Status:** accepted · **Date:** 2026-12-15

## Context
Sensors report a variable set of metrics. Queries aggregate selected metrics over selected sensors and a time range.

## Decision
One row per metric value:

```
sensors(id text pk, name text, latitude double null, longitude double null, created_at timestamptz)
readings(id bigint identity pk,
         sensor_id text fk -> sensors.id,
         metric text check (metric in (...allowlist...)),
         value double precision not null,
         recorded_at timestamptz not null,
         received_at timestamptz not null default now(),
         unique (sensor_id, metric, recorded_at))
```
The unique constraint's index `(sensor_id, metric, recorded_at)` serves both the range aggregates and the "latest" lookup.

## Rationale
- Adding a metric needs no migration of the readings table: only the allowlist changes.
- Aggregation is a single `SELECT sensor_id, metric, <fn>(value), count(*) … GROUP BY sensor_id, metric`.
- The unique key gives idempotent upserts (FR3) for free via `INSERT … ON CONFLICT DO UPDATE`.

## Alternatives rejected
- **Wide table** (one column per metric): sparse rows, a migration per new metric, and awkward NULL handling in aggregates.
- **JSONB payload**: flexible, but aggregates need casts and expression indexes, and validation moves out of the DB.

## Consequences
- More rows (one per metric per reading). Fine at PoC scale; at production scale use time partitioning (TimescaleDB hypertables or native partitions) and continuous aggregates.
