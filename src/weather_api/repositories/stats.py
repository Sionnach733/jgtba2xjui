"""Aggregation queries over readings. SQL only; no business rules, no HTTP."""

from collections.abc import Callable, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Any

from sqlalchemy import String, bindparam, func, select, true
from sqlalchemy.dialects.postgresql import ARRAY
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

    async def latest(
        self, *, sensor_ids: Sequence[str], metrics: Sequence[MetricName]
    ) -> dict[tuple[str, MetricName], MetricStat]:
        """The most recent reading for every (sensor, metric) pair (ADR-0002).

        One ``LATERAL (... ORDER BY recorded_at DESC LIMIT 1)`` per pair: a single backward
        probe of the ``(sensor_id, metric, recorded_at)`` index, so the cost doesn't grow with
        history. (``DISTINCT ON`` would read and sort every reading of every pair: measured
        at 100k rows and 153 ms versus 10 rows and 0.17 ms on 1M readings.)
        Pairs without data are absent from the result.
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
        newest = (
            select(Reading.value, Reading.recorded_at)
            .where(Reading.sensor_id == sensor.c.id, Reading.metric == metric.c.name)
            .order_by(Reading.recorded_at.desc())
            .limit(1)
            .lateral("newest")
        )
        stmt = (
            select(sensor.c.id, metric.c.name, newest.c.value, newest.c.recorded_at)
            .select_from(sensor)
            .join(metric, true())
            .join(newest, true())
        )
        result = await self._session.execute(stmt)
        return {
            (sensor_id, MetricName(name)): MetricStat(value=value, count=1, recorded_at=when)
            for sensor_id, name, value, when in result.all()
        }
