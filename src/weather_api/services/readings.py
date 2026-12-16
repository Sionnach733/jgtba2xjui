"""Reading use cases. Owns the transaction boundary; raises domain errors."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.domain.metrics import MetricName
from weather_api.domain.readings import ReadingValues, flatten_last_wins
from weather_api.errors import NotFoundError
from weather_api.repositories.readings import ReadingRepository
from weather_api.repositories.sensors import SensorRepository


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

    async def _require_sensor(self, sensor_id: str) -> None:
        # Sensors are never deleted, so checking first can't race with a delete; the FK
        # still guarantees integrity regardless.
        if await self._sensors.get(sensor_id) is None:
            msg = f"Sensor '{sensor_id}' does not exist."
            raise NotFoundError(msg)
