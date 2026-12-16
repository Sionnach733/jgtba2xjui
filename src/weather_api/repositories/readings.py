"""Reading persistence. SQL only; no business rules, no HTTP."""

from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.db.models import Reading
from weather_api.domain.metrics import MetricName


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
