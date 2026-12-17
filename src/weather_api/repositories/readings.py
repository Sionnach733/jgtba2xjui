"""Reading persistence. SQL only; no business rules, no HTTP."""

from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.db.models import Reading
from weather_api.domain.metrics import MetricName
from weather_api.domain.readings import Position, SensorReading


def rows_in_lock_order(
    sensor_id: str, values: Mapping[tuple[MetricName, datetime], float]
) -> list[dict[str, object]]:
    """Rows sorted by (metric, recorded_at), whatever order the client sent them in.

    An upsert locks rows in VALUES order. If two overlapping batches listed the same rows in
    different orders, each could hold a lock the other needs and PostgreSQL would abort one
    with "deadlock detected". One global order for every writer makes that impossible.
    """
    return [
        {"sensor_id": sensor_id, "metric": metric.value, "value": value, "recorded_at": when}
        for (metric, when), value in sorted(values.items(), key=lambda kv: kv[0])
    ]


class ReadingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(
        self, *, sensor_id: str, values: Mapping[tuple[MetricName, datetime], float]
    ) -> int:
        """Store one row per (metric, recorded_at); existing rows are overwritten.

        One multi-row ``INSERT ... ON CONFLICT DO UPDATE``: atomic, one round trip, last
        write wins (FR3). Keys must be unique: PostgreSQL refuses to update the same row twice
        in one statement, so callers de-duplicate first (``flatten_last_wins``). Rows go in a
        fixed order so concurrent writers can't deadlock. Returns the row count.
        """
        if not values:
            return 0
        stmt = insert(Reading).values(rows_in_lock_order(sensor_id, values))
        stmt = stmt.on_conflict_do_update(
            index_elements=[Reading.sensor_id, Reading.metric, Reading.recorded_at],
            set_={"value": stmt.excluded.value, "received_at": func.now()},
        )
        await self._session.execute(stmt)
        return len(values)

    async def page(  # keyword-only filters of one query, not a smell
        self,
        *,
        sensor_ids: Sequence[str] | None,
        metrics: Sequence[MetricName] | None,
        start: datetime,
        end: datetime,
        after: Position | None,
        limit: int,
    ) -> list[SensorReading]:
        """Up to ``limit`` items, newest first: one per (sensor, instant) in ``[start, end)``.

        One ``GROUP BY recorded_at, sensor_id`` with ``ORDER BY recorded_at DESC, sensor_id
        DESC LIMIT n``. A backward scan of ``(recorded_at, sensor_id)``, or of
        ``(sensor_id, recorded_at)`` for one sensor, delivers rows already in that order, so
        PostgreSQL stops after ``limit`` groups without sorting. Keyset paging: the next page
        starts strictly after the last position, so the cost per page doesn't grow with depth.
        Metric names and values come back as two arrays in the same (metric) order: typed
        float8 values, no JSON round trip.
        """
        stmt = (
            select(
                Reading.sensor_id,
                Reading.recorded_at,
                func.array_agg(aggregate_order_by(Reading.metric, Reading.metric)),
                func.array_agg(aggregate_order_by(Reading.value, Reading.metric)),
            )
            .where(Reading.recorded_at >= start, Reading.recorded_at < end)
            .group_by(Reading.recorded_at, Reading.sensor_id)
            .order_by(Reading.recorded_at.desc(), Reading.sensor_id.desc())
            .limit(limit)
        )
        if sensor_ids is not None:
            stmt = stmt.where(Reading.sensor_id.in_(sensor_ids))
        if metrics is not None:
            stmt = stmt.where(Reading.metric.in_([m.value for m in metrics]))
        if after is not None:
            stmt = stmt.where(
                # The plain bound lets either index start its scan at the position; the row
                # comparison then breaks ties between sensors at that same instant.
                Reading.recorded_at <= after.recorded_at,
                tuple_(Reading.recorded_at, Reading.sensor_id)
                < tuple_(after.recorded_at, after.sensor_id),
            )
        result = await self._session.execute(stmt)
        return [
            SensorReading(
                sensor_id=sensor_id,
                recorded_at=recorded_at,
                values={MetricName(m): v for m, v in zip(names, values, strict=True)},
            )
            for sensor_id, recorded_at, names, values in result.all()
        ]
