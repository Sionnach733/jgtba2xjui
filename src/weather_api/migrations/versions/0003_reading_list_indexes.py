"""Indexes for listing readings newest first (#42, FR9, ADR-0006).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-17

The unique (sensor_id, metric, recorded_at) index orders rows by metric first, so it can't
deliver one sensor's readings in time order across metrics (PostgreSQL 17 has no skip scan).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Plain CREATE INDEX locks writes while it builds; fine for a PoC table. On a large
    # production table: CREATE INDEX CONCURRENTLY, outside a transaction
    # (op.get_context().autocommit_block()).
    op.create_index(
        op.f("ix_readings_sensor_id_recorded_at"), "readings", ["sensor_id", "recorded_at"]
    )
    op.create_index(
        op.f("ix_readings_recorded_at_sensor_id"), "readings", ["recorded_at", "sensor_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_readings_recorded_at_sensor_id"), table_name="readings")
    op.drop_index(op.f("ix_readings_sensor_id_recorded_at"), table_name="readings")
