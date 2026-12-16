"""Sensor persistence. SQL only; no business rules, no HTTP."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.db.models import Sensor


class SensorRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def insert_if_absent(
        self, *, sensor_id: str, name: str, latitude: float | None, longitude: float | None
    ) -> Sensor | None:
        """Insert and return the new sensor, or None if the id is already taken.

        A single ``INSERT ... ON CONFLICT DO NOTHING RETURNING`` is atomic, so two concurrent
        registrations of the same id can't both succeed, and no exception is needed to detect
        the duplicate.
        """
        stmt = (
            insert(Sensor)
            .values(id=sensor_id, name=name, latitude=latitude, longitude=longitude)
            .on_conflict_do_nothing(index_elements=[Sensor.id])
            .returning(Sensor)
        )
        return (await self._session.scalars(stmt)).one_or_none()

    async def get(self, sensor_id: str) -> Sensor | None:
        return await self._session.get(Sensor, sensor_id)

    async def existing_ids(self, sensor_ids: Sequence[str]) -> set[str]:
        stmt = select(Sensor.id).where(Sensor.id.in_(sensor_ids))
        return set((await self._session.scalars(stmt)).all())

    async def ids_in_order(self, *, limit: int) -> list[str]:
        stmt = select(Sensor.id).order_by(Sensor.id).limit(limit)
        return list((await self._session.scalars(stmt)).all())

    async def list(self, *, limit: int, offset: int) -> Sequence[Sensor]:
        stmt = select(Sensor).order_by(Sensor.id).limit(limit).offset(offset)
        return (await self._session.scalars(stmt)).all()
