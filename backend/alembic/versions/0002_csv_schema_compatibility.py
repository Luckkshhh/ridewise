"""Make events and historical_demand compatible with CSV datasets.

Revision ID: 0002_csv_schema_compatibility
Revises: 0001_initial_postgis_schema
Create Date: 2026-12-28 23:10:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_csv_schema_compatibility"
down_revision: Union[str, Sequence[str], None] = "0001_initial_postgis_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- events ---
    op.alter_column(
        "events",
        "zone_id",
        existing_type=sa.String(length=32),
        nullable=True,
    )
    op.alter_column(
        "events",
        "estimated_attendance",
        existing_type=sa.Integer(),
        nullable=True,
    )
    op.add_column("events", sa.Column("latitude", sa.Float(), nullable=True))
    op.add_column("events", sa.Column("longitude", sa.Float(), nullable=True))
    op.add_column(
        "events",
        sa.Column("end_datetime", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "events",
        sa.Column("attendance_source", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "events",
        sa.Column("source_url", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "events",
        sa.Column("data_status", sa.String(length=50), nullable=True),
    )
    op.create_index("ix_events_data_status", "events", ["data_status"], unique=False)

    op.drop_constraint("ck_events_attendance_non_negative", "events", type_="check")
    op.create_check_constraint(
        "ck_events_attendance_non_negative",
        "events",
        "estimated_attendance IS NULL OR estimated_attendance >= 0",
    )
    op.create_check_constraint(
        "ck_events_latitude_range",
        "events",
        "latitude IS NULL OR (latitude >= -90.0 AND latitude <= 90.0)",
    )
    op.create_check_constraint(
        "ck_events_longitude_range",
        "events",
        "longitude IS NULL OR (longitude >= -180.0 AND longitude <= 180.0)",
    )

    # --- historical_demand ---
    op.add_column(
        "historical_demand",
        sa.Column("data_status", sa.String(length=50), nullable=True),
    )
    op.create_index(
        "ix_historical_demand_data_status",
        "historical_demand",
        ["data_status"],
        unique=False,
    )
    op.create_unique_constraint(
        "uq_historical_demand_timestamp_zone",
        "historical_demand",
        ["timestamp", "zone_id"],
    )


def downgrade() -> None:
    # --- historical_demand ---
    op.drop_constraint(
        "uq_historical_demand_timestamp_zone",
        "historical_demand",
        type_="unique",
    )
    op.drop_index("ix_historical_demand_data_status", table_name="historical_demand")
    op.drop_column("historical_demand", "data_status")

    # --- events ---
    op.drop_constraint("ck_events_longitude_range", "events", type_="check")
    op.drop_constraint("ck_events_latitude_range", "events", type_="check")
    op.drop_constraint("ck_events_attendance_non_negative", "events", type_="check")
    op.create_check_constraint(
        "ck_events_attendance_non_negative",
        "events",
        "estimated_attendance >= 0",
    )

    op.drop_index("ix_events_data_status", table_name="events")
    op.drop_column("events", "data_status")
    op.drop_column("events", "source_url")
    op.drop_column("events", "attendance_source")
    op.drop_column("events", "end_datetime")
    op.drop_column("events", "longitude")
    op.drop_column("events", "latitude")
    op.alter_column(
        "events",
        "estimated_attendance",
        existing_type=sa.Integer(),
        nullable=False,
    )
    op.alter_column(
        "events",
        "zone_id",
        existing_type=sa.String(length=32),
        nullable=False,
    )
