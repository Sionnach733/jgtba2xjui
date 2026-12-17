"""ORM models. Schema per docs/adr/0003-reading-storage-model.md.

Constraints are named by convention so integrity errors are identifiable and Alembic
autogenerate diffs are stable.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Identity,
    Index,
    MetaData,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from weather_api.domain.metrics import METRICS, MetricName
from weather_api.domain.sensors import SENSOR_ID_MAX_LEN, SENSOR_NAME_MAX_LEN

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

METRIC_MAX_LEN = 32

# Built from the enum (trusted, constant values), never from user input.
_METRIC_LIST = ", ".join(f"'{m.value}'" for m in MetricName)
# Per-metric physical bounds (FR7), mirrored by migration 0002.
_VALUE_IN_RANGE = " OR ".join(
    f"(metric = '{m.value}' AND value BETWEEN {s.min} AND {s.max})" for m, s in METRICS.items()
)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Sensor(Base):
    __tablename__ = "sensors"
    __table_args__ = (
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
    )

    id: Mapped[str] = mapped_column(String(SENSOR_ID_MAX_LEN), primary_key=True)
    name: Mapped[str] = mapped_column(String(SENSOR_NAME_MAX_LEN))
    latitude: Mapped[float | None] = mapped_column(Double)
    longitude: Mapped[float | None] = mapped_column(Double)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Reading(Base):
    __tablename__ = "readings"
    __table_args__ = (
        # Also the index for range aggregates and "latest" lookups (leading columns match).
        UniqueConstraint("sensor_id", "metric", "recorded_at"),
        # Listing readings newest first (FR9, ADR-0006): per sensor, and across sensors.
        Index("ix_readings_sensor_id_recorded_at", "sensor_id", "recorded_at"),
        Index("ix_readings_recorded_at_sensor_id", "recorded_at", "sensor_id"),
        CheckConstraint(f"metric IN ({_METRIC_LIST})", name="metric_allowed"),
        # In PostgreSQL NaN sorts above Infinity, so this also rejects NaN.
        CheckConstraint(
            "value > '-Infinity'::float8 AND value < 'Infinity'::float8", name="value_finite"
        ),
        CheckConstraint(_VALUE_IN_RANGE, name="value_in_range"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    sensor_id: Mapped[str] = mapped_column(
        String(SENSOR_ID_MAX_LEN), ForeignKey("sensors.id", ondelete="RESTRICT")
    )
    metric: Mapped[str] = mapped_column(String(METRIC_MAX_LEN))
    value: Mapped[float] = mapped_column(Double)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
