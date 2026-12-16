"""Aggregation queries over readings. SQL only; no business rules, no HTTP."""

from collections.abc import Callable, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.db.models import Reading
from weather_api.domain.metrics import MetricName
from weather_api.domain.stats import MetricStat, Statistic

# The statistic is an enum mapped to a SQL function object: user input never becomes SQL.
_AGGREGATES: MappingProxyType[Statistic, Callable[[Any], Any]] = MappingProxyType(
    {
        Statistic.MIN: func.min,
        Statistic.MAX: func.max,
        Statistic.SUM: func.sum,
        Statistic.AVG: func.avg,
    }
)


class StatsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def aggregate(
        self,
        *,
        sensor_ids: Sequence[str],
        metrics: Sequence[MetricName],
        statistic: Statistic,
        start: datetime,
        end: datetime,
    ) -> dict[tuple[str, MetricName], MetricStat]:
        """One ``GROUP BY sensor_id, metric`` over ``start <= recorded_at < end``.

        The WHERE clause matches the leading columns of the unique index
        ``(sensor_id, metric, recorded_at)``, so PostgreSQL reads only the requested rows.
        Pairs without data are absent from the result.
        """
        aggregate = _AGGREGATES[statistic](Reading.value)
        stmt = (
            select(Reading.sensor_id, Reading.metric, aggregate, func.count())
            .where(
                Reading.sensor_id.in_(sensor_ids),
                Reading.metric.in_([m.value for m in metrics]),
                Reading.recorded_at >= start,
                Reading.recorded_at < end,
            )
            .group_by(Reading.sensor_id, Reading.metric)
        )
        result = await self._session.execute(stmt)
        return {
            (sensor_id, MetricName(metric)): MetricStat(value=float(value), count=count)
            for sensor_id, metric, value, count in result.all()
        }
