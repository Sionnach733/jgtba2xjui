"""Reading persistence. SQL only; no business rules, no HTTP."""

from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy import String, bindparam, func, select, true, tuple_
from sqlalchemy.dialects.postgresql import ARRAY, aggregate_order_by, insert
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

    async def page(
        self,
        *,
        sensor_ids: Sequence[str],
        metrics: Sequence[MetricName],
        start: datetime,
        end: datetime,
        after: Position | None,
        limit: int,
    ) -> list[SensorReading]:
        """Up to ``limit`` items, newest first: one per (sensor, instant) in ``[start, end)``.

        For every (sensor, metric) pair, a ``LATERAL (... ORDER BY recorded_at DESC LIMIT n)``
        backward probe of the unique ``(sensor_id, metric, recorded_at)`` index; the outer
        query groups those rows by instant and keeps the newest ``n``. That is exact: an
        instant among the newest ``n`` items is among the newest ``n`` rows of every metric
        stored at it. And it is bounded whatever the filters: at most ``pairs x n`` index
        rows per page. (Scanning a time index and filtering by sensor or metric instead can
        read the whole range when the filter is selective: #43 review.)

        Keyset paging: every probe starts strictly after the last position, so a page costs
        the same at any depth. Names and values come back as two arrays in the same (metric)
        order: typed float8 values, no JSON round trip.
        """
        sensor = (
            func.unnest(bindparam("sensor_ids", list(sensor_ids), type_=ARRAY(String)))
            .table_valued("id")
            .render_derived(name="s")
        )
        metric = (
            func.unnest(bindparam("metrics", [m.value for m in metrics], type_=ARRAY(String)))
            .table_valued("name")
            .render_derived(name="m")
        )
        conditions = [
            Reading.sensor_id == sensor.c.id,
            Reading.metric == metric.c.name,
            Reading.recorded_at >= start,
            Reading.recorded_at < end,
        ]
        if after is not None:
            conditions += [
                # The plain bound narrows the index range; the row comparison breaks ties
                # between sensors at that same instant.
                Reading.recorded_at <= after.recorded_at,
                tuple_(Reading.recorded_at, Reading.sensor_id)
                < tuple_(after.recorded_at, after.sensor_id),
            ]
        newest = (
            select(Reading.recorded_at, Reading.value)
            .where(*conditions)
            .order_by(Reading.recorded_at.desc())
            .limit(limit)
            .lateral("newest")
        )
        stmt = (
            select(
                sensor.c.id,
                newest.c.recorded_at,
                func.array_agg(aggregate_order_by(metric.c.name, metric.c.name)),
                func.array_agg(aggregate_order_by(newest.c.value, metric.c.name)),
            )
            .select_from(sensor)
            .join(metric, true())
            .join(newest, true())
            .group_by(newest.c.recorded_at, sensor.c.id)
            .order_by(newest.c.recorded_at.desc(), sensor.c.id.desc())
            .limit(limit)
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
