# ADR-0006: Listing readings with keyset pagination

**Status:** accepted · **Date:** 2026-12-17

## Context
Clients need the raw readings behind the statistics, for one sensor or across sensors (#42, FR9). The table grows without bound (one row per sensor, metric and instant), so the listing must stay cheap however much history exists and however deep a client pages.

## Decision
- **Two endpoints, one model:** `GET /api/v1/sensors/{sensor_id}/readings` and `GET /api/v1/readings` (optional `sensor_ids`, ≤ 50; omitted means every sensor, capped at 50 like stats, with more → 422 asking for `sensor_ids`). Both require a range `[from, to)` of at most 31 days and take an optional `metrics` filter.
- **Grouped by instant:** one item per sensor per `recorded_at`, `{sensor_id, recorded_at, metrics: {...}}`, the same shape clients POST. Grouping runs in SQL (`GROUP BY recorded_at, sensor_id`, see the query below); names and values come back as two `array_agg(... ORDER BY metric)` arrays, so values stay float8 with no JSON round trip.
- **Newest first, keyset pagination.** Items are ordered by `(recorded_at DESC, sensor_id DESC)`, a total order because there is one item per sensor per instant. The next page starts strictly after the last item: `recorded_at <= :at AND (recorded_at, sensor_id) < (:at, :sensor_id)`. The plain bound narrows each index probe; the row comparison breaks ties between sensors at the same instant.
- **Opaque cursor:** base64url of `{"at", "sensor_id"}`. It's parsed into typed values (ISO 8601 with an offset, the sensor-id pattern, ≤ 200 characters) or rejected with one generic 422 that never echoes the input. It isn't signed: it only says where the previous page ended, and every filter is re-applied from the query, so a forged or foreign cursor can reposition a listing but never widen it.
- **One probe per (sensor, metric) pair, on the existing unique index.** For each pair, `LATERAL (… WHERE sensor_id = s AND metric = m AND recorded_at in range [and after the cursor] ORDER BY recorded_at DESC LIMIT n+1)` is a backward probe of `(sensor_id, metric, recorded_at)`. The outer query groups those rows by instant and keeps the newest n+1.
  - **Exact:** an instant among the newest n items is among the newest n rows of every metric stored at it, so no value is missed.
  - **Bounded whatever the filters:** a page reads at most `pairs × (n+1)` index rows, with pairs ≤ 50 sensors × 5 metrics. The integration test checks this with `EXPLAIN ANALYZE`.
  - **No new indexes:** this is the same pattern as the "latest" stats query (ADR-0002).

## Why not offset pagination
`OFFSET n` reads and discards n rows, so deep pages get slower and a page can skip or repeat items when new readings arrive between requests. Keyset pages cost the same at any depth and are stable under concurrent ingest.

## Why not time-ordered indexes
The first version added `(sensor_id, recorded_at)` and `(recorded_at, sensor_id)` indexes and scanned them backwards, which is fast when every row matches. Code review on #43 showed the flaw: `sensor_ids` and `metrics` then become row filters. With a selective filter, such as one metric across many sensors where few report it, a page reads the whole 31-day range before it finds `limit` items. Capping "all sensors" at 50 and probing per pair makes the worst case explicit, and avoids two extra indexes on every write.

## Consequences
- **A small sort per page:** the outer query sorts at most `pairs × (n+1)` rows (worst case 250 × 1001), not the table. The common case (default limit 100, a few sensors) is a few hundred rows.
- **"All sensors" stops at 50:** beyond that, clients pass `sensor_ids`, the same rule and message as stats.
- **No total count:** clients page until `next_cursor` is null. A count would need a scan of the whole range.
- **Items may be partial:** an instant shows only the metrics stored for it (or requested). A metric written later for the same instant appears on re-read.
