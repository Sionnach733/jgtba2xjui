"""Reading use cases. Owns the transaction boundary; raises domain errors."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.domain.metrics import MetricName
from weather_api.domain.readings import Position, ReadingPage, ReadingValues, flatten_last_wins
from weather_api.errors import NotFoundError
from weather_api.repositories.readings import ReadingRepository
from weather_api.repositories.sensors import SensorRepository
from weather_api.services.sensors import require_known_sensors


@dataclass(frozen=True, slots=True)
class StoredReadings:
    sensor_id: str
    recorded_at: datetime
    values: Mapping[MetricName, float]


class ReadingService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._sensors = SensorRepository(session)
        self._readings = ReadingRepository(session)

    async def record(
        self,
        *,
        sensor_id: str,
        recorded_at: datetime | None,
        values: Mapping[MetricName, float],
    ) -> StoredReadings:
        await self._require_sensor(sensor_id)
        # One timestamp for every metric in the submission, so they stay grouped.
        when = recorded_at or datetime.now(UTC)
        await self._readings.upsert(
            sensor_id=sensor_id, values=flatten_last_wins([ReadingValues(when, values)])
        )
        await self._session.commit()
        return StoredReadings(sensor_id=sensor_id, recorded_at=when, values=dict(values))

    async def record_batch(self, *, sensor_id: str, items: Sequence[ReadingValues]) -> int:
        """Store every item in one statement and one transaction: all or nothing.

        Validation has already happened at the boundary, so a failure here is a database
        error, and the whole transaction rolls back. Returns distinct values written.
        """
        await self._require_sensor(sensor_id)
        stored = await self._readings.upsert(sensor_id=sensor_id, values=flatten_last_wins(items))
        await self._session.commit()
        return stored

    async def for_sensor(  # keyword-only query filters
        self,
        *,
        sensor_id: str,
        metrics: Sequence[MetricName] | None,
        start: datetime,
        end: datetime,
        after: Position | None,
        limit: int,
    ) -> ReadingPage:
        """One sensor's readings in [start, end), newest first (FR9). 404 if unknown."""
        await self._require_sensor(sensor_id)
        return await self._page(
            sensor_ids=[sensor_id], metrics=metrics, start=start, end=end, after=after, limit=limit
        )

    async def across_sensors(  # keyword-only query filters
        self,
        *,
        sensor_ids: Sequence[str] | None,
        metrics: Sequence[MetricName] | None,
        start: datetime,
        end: datetime,
        after: Position | None,
        limit: int,
    ) -> ReadingPage:
        """Readings of the given sensors (or all) in [start, end), newest first (FR9).

        Unlike stats, "all sensors" needs no cap: the page size bounds the work, not the
        number of sensors.
        """
        if sensor_ids is not None:
            await require_known_sensors(self._sensors, sensor_ids)
        return await self._page(
            sensor_ids=sensor_ids, metrics=metrics, start=start, end=end, after=after, limit=limit
        )

    async def _page(  # keyword-only query filters
        self,
        *,
        sensor_ids: Sequence[str] | None,
        metrics: Sequence[MetricName] | None,
        start: datetime,
        end: datetime,
        after: Position | None,
        limit: int,
    ) -> ReadingPage:
        # One extra item says whether another page exists, without a COUNT(*).
        items = await self._readings.page(
            sensor_ids=sensor_ids,
            metrics=metrics,
            start=start,
            end=end,
            after=after,
            limit=limit + 1,
        )
        if len(items) <= limit:
            return ReadingPage(items=items, next=None)
        last = items[limit - 1]
        return ReadingPage(
            items=items[:limit],
            next=Position(recorded_at=last.recorded_at, sensor_id=last.sensor_id),
        )

    async def _require_sensor(self, sensor_id: str) -> None:
        # Sensors are never deleted, so checking first can't race with a delete; the FK
        # still guarantees integrity regardless.
        if await self._sensors.get(sensor_id) is None:
            msg = f"Sensor '{sensor_id}' does not exist."
            raise NotFoundError(msg)
