"""Statistics use case (FR4, FR5, FR6). Read-only; raises domain errors."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.domain.metrics import MetricName
from weather_api.domain.stats import SensorStats, Statistic, fill_missing
from weather_api.errors import NotFoundError
from weather_api.repositories.sensors import SensorRepository
from weather_api.repositories.stats import StatsRepository


class StatsService:
    def __init__(self, session: AsyncSession) -> None:
        self._sensors = SensorRepository(session)
        self._stats = StatsRepository(session)

    async def over_range(
        self,
        *,
        sensor_ids: Sequence[str],
        metrics: Sequence[MetricName],
        statistic: Statistic,
        start: datetime,
        end: datetime,
    ) -> list[SensorStats]:
        known = await self._sensors.existing_ids(sensor_ids)
        unknown = [s for s in sensor_ids if s not in known]
        if unknown:
            # Ids passed the sensor-id pattern at the boundary, so they are safe to echo.
            msg = f"Unknown sensor ids: {', '.join(sorted(unknown))}."
            raise NotFoundError(msg)
        found = await self._stats.aggregate(
            sensor_ids=sensor_ids, metrics=metrics, statistic=statistic, start=start, end=end
        )
        return fill_missing(sensor_ids, metrics, found)
