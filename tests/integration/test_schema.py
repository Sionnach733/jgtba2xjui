from datetime import UTC, datetime, timedelta

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Connection, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from weather_api.config import Settings
from weather_api.db.migrate import downgrade_to_base, upgrade_to_head
from weather_api.db.models import Base, Reading, Sensor
from weather_api.domain.metrics import METRICS, MetricName

pytestmark = [pytest.mark.integration]

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def test_migrations_round_trip(migrated_db: Settings) -> None:
    downgrade_to_base(migrated_db)
    upgrade_to_head(migrated_db)


def _diff(sync_conn: Connection) -> list[object]:
    return list(compare_metadata(MigrationContext.configure(sync_conn), Base.metadata))


@pytest.mark.anyio
async def test_models_match_migrations(connection: AsyncConnection) -> None:
    assert await connection.run_sync(_diff) == []


@pytest.mark.anyio
async def test_statement_timeout_is_set_on_connections(connection: AsyncConnection) -> None:
    assert (await connection.execute(text("SHOW statement_timeout"))).scalar_one() == "5s"


async def _add_sensor(session: AsyncSession, sensor_id: str = "s1") -> None:
    session.add(Sensor(id=sensor_id, name="Roof"))
    await session.flush()


@pytest.mark.anyio
async def test_reading_round_trip(db_session: AsyncSession) -> None:
    await _add_sensor(db_session)
    db_session.add(Reading(sensor_id="s1", metric="temperature", value=21.5, recorded_at=T0))
    await db_session.flush()

    row = (await db_session.execute(select(Reading))).scalar_one()
    assert (row.sensor_id, row.metric, row.value, row.recorded_at) == (
        "s1",
        "temperature",
        21.5,
        T0,
    )
    assert row.received_at is not None


@pytest.mark.anyio
async def test_duplicate_sensor_metric_timestamp_rejected(db_session: AsyncSession) -> None:
    await _add_sensor(db_session)
    row = {"sensor_id": "s1", "metric": "humidity", "value": 50.0, "recorded_at": T0}
    await db_session.execute(insert(Reading), [row])

    with pytest.raises(IntegrityError, match="uq_readings_sensor_id_metric_recorded_at"):
        await db_session.execute(insert(Reading), [row])


@pytest.mark.anyio
async def test_unknown_metric_rejected_by_database(db_session: AsyncSession) -> None:
    await _add_sensor(db_session)

    with pytest.raises(IntegrityError, match="ck_readings_metric_allowed"):
        await db_session.execute(
            insert(Reading),
            [{"sensor_id": "s1", "metric": "mood", "value": 1.0, "recorded_at": T0}],
        )


@pytest.mark.anyio
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
async def test_non_finite_values_rejected_by_database(
    db_session: AsyncSession, value: float
) -> None:
    await _add_sensor(db_session)

    with pytest.raises(IntegrityError, match="ck_readings_value_finite"):
        await db_session.execute(
            insert(Reading),
            [{"sensor_id": "s1", "metric": "temperature", "value": value, "recorded_at": T0}],
        )


@pytest.mark.anyio
async def test_reading_for_unknown_sensor_rejected(db_session: AsyncSession) -> None:
    with pytest.raises(IntegrityError, match="fk_readings_sensor_id_sensors"):
        await db_session.execute(
            insert(Reading),
            [{"sensor_id": "ghost", "metric": "temperature", "value": 1.0, "recorded_at": T0}],
        )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("latitude", "longitude", "constraint"),
    [(90.1, 0.0, "ck_sensors_latitude_range"), (0.0, -180.1, "ck_sensors_longitude_range")],
)
async def test_sensor_coordinates_bounded_by_database(
    db_session: AsyncSession, latitude: float, longitude: float, constraint: str
) -> None:
    db_session.add(Sensor(id="s1", name="Roof", latitude=latitude, longitude=longitude))

    with pytest.raises(IntegrityError, match=constraint):
        await db_session.flush()


@pytest.mark.anyio
@pytest.mark.parametrize("metric", list(MetricName))
async def test_database_range_check_matches_metric_registry(
    db_session: AsyncSession, metric: MetricName
) -> None:
    """The migration's CHECK is a frozen copy of the registry bounds; keep them in step.

    Alembic's drift check doesn't compare CHECK constraints, so this test does.
    """
    await _add_sensor(db_session)
    spec = METRICS[metric]
    for offset, value in enumerate((spec.min, spec.max)):
        recorded_at = T0 + timedelta(seconds=offset)
        await db_session.execute(
            insert(Reading),
            [{"sensor_id": "s1", "metric": metric, "value": value, "recorded_at": recorded_at}],
        )

    for value in (spec.min - 0.001, spec.max + 0.001):
        # Each rejected insert gets its own SAVEPOINT, rolled back on the error, so the
        # outer test transaction stays usable for the next case.
        with pytest.raises(IntegrityError, match="ck_readings_value_in_range"):
            async with db_session.begin_nested():
                await db_session.execute(
                    insert(Reading),
                    [{"sensor_id": "s1", "metric": metric, "value": value, "recorded_at": T0}],
                )
