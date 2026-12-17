# ADR-0006: Listing readings with keyset pagination

**Status:** accepted · **Date:** 2026-12-17

## Context
Clients need the raw readings behind the statistics, for one sensor or across sensors (#42, FR9). The table grows without bound (one row per sensor, metric and instant), so the listing must stay cheap however much history exists and however deep a client pages.

## Decision
- **Two endpoints, one model:** `GET /api/v1/sensors/{sensor_id}/readings` and `GET /api/v1/readings` (optional `sensor_ids`, ≤ 50). Both require a range `[from, to)` of at most 31 days and take an optional `metrics` filter.
- **Grouped by instant:** one item per sensor per `recorded_at`, `{sensor_id, recorded_at, metrics: {...}}`, the same shape clients POST. Grouping runs in SQL (`GROUP BY recorded_at, sensor_id`); names and values come back as two `array_agg(... ORDER BY metric)` arrays, so values stay float8 with no JSON round trip.
- **Newest first, keyset pagination.** Items are ordered by `(recorded_at DESC, sensor_id DESC)`, a total order because there is one item per sensor per instant. The next page starts strictly after the last item: `recorded_at <= :at AND (recorded_at, sensor_id) < (:at, :sensor_id)`. The plain bound lets either index start its scan at the position; the row comparison breaks ties between sensors at the same instant.
- **Opaque cursor:** base64url of `{"at", "sensor_id"}`. It's parsed into typed values (ISO 8601 with an offset, the sensor-id pattern, ≤ 200 characters) or rejected with one generic 422 that never echoes the input. It isn't signed: it only says where the previous page ended, and every filter is re-applied from the query, so a forged or foreign cursor can reposition a listing but never widen it.
- **Two indexes (migration 0003):** `(sensor_id, recorded_at)` for one sensor and `(recorded_at, sensor_id)` across sensors. A backward scan delivers rows in page order, so PostgreSQL stops after `limit` groups. The only sort is an incremental one that orders the ≤ 5 metrics within each group. The unique `(sensor_id, metric, recorded_at)` index can't serve this: it orders by metric first, and PostgreSQL 17 has no skip scan.

## Why not offset pagination
`OFFSET n` reads and discards n rows, so deep pages get slower and a page can skip or repeat items when new readings arrive between requests. Keyset pages cost the same at any depth and are stable under concurrent ingest.

## Consequences
- **Two more indexes on the write path:** every reading row now updates three indexes instead of one. Measured at PoC scale this is noise; at high ingest rates it's the price of reading back, and it would be revisited with time partitioning (each partition's indexes stay small) or by serving listings from a replica.
- **No total count:** clients page until `next_cursor` is null. A count would need a scan of the whole range.
- **Items may be partial:** an instant shows only the metrics stored for it (or requested). A metric written later for the same instant appears on re-read.
