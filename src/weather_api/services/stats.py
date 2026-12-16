"""Statistics use case (FR4, FR5, FR6). Read-only; raises domain errors."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.domain.metrics import MetricName
from weather_api.domain.stats import MAX_SENSORS_PER_QUERY, SensorStats, Statistic, fill_missing
from weather_api.errors import DomainValidationError, FieldError, NotFoundError
from weather_api.repositories.sensors import SensorRepository
from weather_api.repositories.stats import StatsRepository

# Omitting sensor_ids covers every sensor, up to the same bound as an explicit list, so one
# limit governs the cost of every stats query (#10; lowered from 1000 after review on #33).
MAX_ALL_SENSORS = MAX_SENSORS_PER_QUERY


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
        ids = await self._resolve(sensor_ids)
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
        ids = await self._resolve(sensor_ids)
        if not ids:
            return []
        found = await self._stats.latest(sensor_ids=ids, metrics=metrics)
        return fill_missing(ids, metrics, found)

    async def _resolve(self, sensor_ids: Sequence[str] | None) -> Sequence[str]:
        """Explicit ids (request order, must exist) or every sensor (id order, capped)."""
        if sensor_ids is None:
            return await self._all_sensor_ids()
        await self._require_known(sensor_ids)
        return sensor_ids

    async def _all_sensor_ids(self) -> list[str]:
        # Fetch one more than the cap: finding it means "too many" without a COUNT(*).
        ids = await self._sensors.ids_in_order(limit=MAX_ALL_SENSORS + 1)
        if len(ids) > MAX_ALL_SENSORS:
            detail = (
                f"More than {MAX_ALL_SENSORS} sensors are registered; pass sensor_ids to filter."
            )
            raise DomainValidationError(
                detail,
                errors=[FieldError(loc=("query", "sensor_ids"), msg="required above the cap")],
            )
        return ids

    async def _require_known(self, sensor_ids: Sequence[str]) -> None:
        known = await self._sensors.existing_ids(sensor_ids)
        unknown = [s for s in sensor_ids if s not in known]
        if unknown:
            # Ids passed the sensor-id pattern at the boundary, so they are safe to echo.
            msg = f"Unknown sensor ids: {', '.join(sorted(unknown))}."
            raise NotFoundError(msg)
