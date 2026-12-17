"""Statistics use case (FR4, FR5, FR6). Read-only; raises domain errors."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.domain.metrics import MetricName
from weather_api.domain.stats import SensorStats, Statistic, fill_missing
from weather_api.repositories.sensors import SensorRepository
from weather_api.repositories.stats import StatsRepository
from weather_api.services.sensors import resolve_sensor_ids


class StatsService:
    def __init__(self, session: AsyncSession) -> None:
        self._sensors = SensorRepository(session)
        self._stats = StatsRepository(session)

    async def over_range(
        self,
        *,
        sensor_ids: Sequence[str] | None,
        metrics: Sequence[MetricName],
        statistic: Statistic,
        start: datetime,
        end: datetime,
    ) -> list[SensorStats]:
        """Stats over [start, end) for the given sensors, or every sensor if None."""
        ids = await resolve_sensor_ids(self._sensors, sensor_ids)
        if not ids:
            return []
        found = await self._stats.aggregate(
            sensor_ids=ids, metrics=metrics, statistic=statistic, start=start, end=end
        )
        return fill_missing(ids, metrics, found)

    async def latest(
        self, *, sensor_ids: Sequence[str] | None, metrics: Sequence[MetricName]
    ) -> list[SensorStats]:
        """The most recent reading per sensor and metric (ADR-0002)."""
        ids = await resolve_sensor_ids(self._sensors, sensor_ids)
        if not ids:
            return []
        found = await self._stats.latest(sensor_ids=ids, metrics=metrics)
        return fill_missing(ids, metrics, found)
