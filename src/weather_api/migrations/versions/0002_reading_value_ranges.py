"""Enforce per-metric physical bounds on readings (FR7).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16

A frozen copy of the bounds in weather_api.domain.metrics at the time of writing. Changing
a bound means a new migration; test_database_range_check_matches_metric_registry fails if the
two drift apart.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALUE_IN_RANGE = (
    "(metric = 'temperature' AND value BETWEEN -90 AND 60)"
    " OR (metric = 'humidity' AND value BETWEEN 0 AND 100)"
    " OR (metric = 'wind_speed' AND value BETWEEN 0 AND 120)"
    " OR (metric = 'pressure' AND value BETWEEN 850 AND 1100)"
    " OR (metric = 'precipitation' AND value BETWEEN 0 AND 500)"
)


def upgrade() -> None:
    # Validates existing rows too; a PoC table is small. On a large production table this
    # would be added NOT VALID, then VALIDATE CONSTRAINT separately to avoid a long lock.
    op.create_check_constraint(op.f("ck_readings_value_in_range"), "readings", VALUE_IN_RANGE)


def downgrade() -> None:
    op.drop_constraint(op.f("ck_readings_value_in_range"), "readings", type_="check")
