"""Sensor use cases. Owns the transaction boundary; raises domain errors."""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.db.models import Sensor
from weather_api.errors import ConflictError, NotFoundError
from weather_api.repositories.sensors import SensorRepository


async def require_known_sensors(sensors: SensorRepository, sensor_ids: Sequence[str]) -> None:
    """404 listing every id that isn't registered (one query, however many ids)."""
    known = await sensors.existing_ids(sensor_ids)
    unknown = [s for s in sensor_ids if s not in known]
    if unknown:
        # Ids passed the sensor-id pattern at the boundary, so they are safe to echo.
        msg = f"Unknown sensor ids: {', '.join(sorted(unknown))}."
        raise NotFoundError(msg)


class SensorService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._sensors = SensorRepository(session)

    async def register(
        self, *, sensor_id: str, name: str, latitude: float | None, longitude: float | None
    ) -> Sensor:
        sensor = await self._sensors.insert_if_absent(
            sensor_id=sensor_id, name=name, latitude=latitude, longitude=longitude
        )
        if sensor is None:
            # sensor_id has passed the id pattern, so it is safe to put in the message.
            msg = f"A sensor with id '{sensor_id}' already exists."
            raise ConflictError(msg)
        await self._session.commit()
        return sensor

    async def get(self, sensor_id: str) -> Sensor:
        sensor = await self._sensors.get(sensor_id)
        if sensor is None:
            msg = f"Sensor '{sensor_id}' does not exist."
            raise NotFoundError(msg)
        return sensor

    async def list(self, *, limit: int, offset: int) -> Sequence[Sensor]:
        return await self._sensors.list(limit=limit, offset=offset)
