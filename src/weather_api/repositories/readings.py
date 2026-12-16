"""Reading persistence. SQL only; no business rules, no HTTP."""

from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.db.models import Reading
from weather_api.domain.metrics import MetricName


class ReadingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(
        self, *, sensor_id: str, values: Mapping[tuple[MetricName, datetime], float]
    ) -> int:
        """Store one row per (metric, recorded_at); existing rows are overwritten.

        One multi-row ``INSERT ... ON CONFLICT DO UPDATE``: atomic, one round trip, and safe
        against concurrent retries of the same reading (last write wins, FR3). Keys must be
        unique: PostgreSQL refuses to update the same row twice in one statement, so callers
        de-duplicate first (``domain.readings.flatten_last_wins``). Returns the row count.
        """
        if not values:
            return 0
        stmt = insert(Reading).values(
            [
                {"sensor_id": sensor_id, "metric": m.value, "value": v, "recorded_at": t}
                for (m, t), v in values.items()
            ]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[Reading.sensor_id, Reading.metric, Reading.recorded_at],
            set_={"value": stmt.excluded.value, "received_at": func.now()},
        )
        await self._session.execute(stmt)
        return len(values)
