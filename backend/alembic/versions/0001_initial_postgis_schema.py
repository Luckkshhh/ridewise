"""Initial RideWise PostGIS schema (empty tables, no sample data).

Revision ID: 0001_initial_postgis_schema
Revises:
Create Date: 2026-12-27 17:05:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry

# revision identifiers, used by Alembic.
revision: str = "0001_initial_postgis_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enable PostGIS extension required for Geometry(POINT, 4326) columns.
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    # 1. Zones (with WGS 84 SRID 4326 PostGIS point + GIST spatial index)
    op.create_table(
        "zones",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column(
            "location",
            Geometry(geometry_type="POINT", srid=4326, spatial_index=False),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "latitude >= -90.0 AND latitude <= 90.0", name="ck_zones_latitude_range"
        ),
        sa.CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0", name="ck_zones_longitude_range"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index(
        "idx_zones_location",
        "zones",
        ["location"],
        unique=False,
        postgresql_using="gist",
    )

    # 2. Events
    op.create_table(
        "events",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=False),
        sa.Column("venue", sa.String(length=200), nullable=False),
        sa.Column("zone_id", sa.String(length=32), nullable=False),
        sa.Column("event_datetime", sa.DateTime(timezone=True), nullable=False),
        sa.Column("estimated_attendance", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("estimated_attendance >= 0", name="ck_events_attendance_non_negative"),
        sa.ForeignKeyConstraint(["zone_id"], ["zones.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_events_category", "events", ["category"], unique=False)
    op.create_index("ix_events_event_datetime", "events", ["event_datetime"], unique=False)
    op.create_index("ix_events_zone_id", "events", ["zone_id"], unique=False)

    # 3. Historical Demand
    op.create_table(
        "historical_demand",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("zone_id", sa.String(length=32), nullable=False),
        sa.Column("ride_demand", sa.Float(), nullable=False),
        sa.CheckConstraint("ride_demand >= 0.0", name="ck_historical_demand_non_negative"),
        sa.ForeignKeyConstraint(["zone_id"], ["zones.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_historical_demand_timestamp", "historical_demand", ["timestamp"], unique=False
    )
    op.create_index(
        "ix_historical_demand_zone_id", "historical_demand", ["zone_id"], unique=False
    )

    # 4. Predictions
    op.create_table(
        "predictions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("zone_id", sa.String(length=32), nullable=False),
        sa.Column("predicted_demand", sa.Float(), nullable=False),
        sa.Column("event_influence", sa.Boolean(), nullable=False),
        sa.CheckConstraint("predicted_demand >= 0.0", name="ck_predictions_demand_non_negative"),
        sa.ForeignKeyConstraint(["zone_id"], ["zones.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_predictions_timestamp", "predictions", ["timestamp"], unique=False)
    op.create_index("ix_predictions_zone_id", "predictions", ["zone_id"], unique=False)

    # 5. Drivers
    op.create_table(
        "drivers",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("current_zone_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("willing_to_reposition", sa.Boolean(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('Available', 'Busy', 'Offline', 'Repositioning')",
            name="ck_drivers_valid_status",
        ),
        sa.ForeignKeyConstraint(["current_zone_id"], ["zones.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_drivers_current_zone_id", "drivers", ["current_zone_id"], unique=False)
    op.create_index("ix_drivers_status", "drivers", ["status"], unique=False)

    # 6. Reposition Recommendations
    op.create_table(
        "reposition_recommendations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("driver_id", sa.String(length=32), nullable=False),
        sa.Column("source_zone_id", sa.String(length=32), nullable=False),
        sa.Column("destination_zone_id", sa.String(length=32), nullable=False),
        sa.Column("estimated_distance_km", sa.Float(), nullable=False),
        sa.Column("priority_score", sa.Float(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "estimated_distance_km >= 0.0",
            name="ck_reposition_recommendations_distance_non_negative",
        ),
        sa.ForeignKeyConstraint(["destination_zone_id"], ["zones.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["driver_id"], ["drivers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_zone_id"], ["zones.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reposition_recommendations_created_at",
        "reposition_recommendations",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_reposition_recommendations_destination_zone_id",
        "reposition_recommendations",
        ["destination_zone_id"],
        unique=False,
    )
    op.create_index(
        "ix_reposition_recommendations_driver_id",
        "reposition_recommendations",
        ["driver_id"],
        unique=False,
    )
    op.create_index(
        "ix_reposition_recommendations_source_zone_id",
        "reposition_recommendations",
        ["source_zone_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_reposition_recommendations_source_zone_id", table_name="reposition_recommendations"
    )
    op.drop_index(
        "ix_reposition_recommendations_driver_id", table_name="reposition_recommendations"
    )
    op.drop_index(
        "ix_reposition_recommendations_destination_zone_id",
        table_name="reposition_recommendations",
    )
    op.drop_index(
        "ix_reposition_recommendations_created_at", table_name="reposition_recommendations"
    )
    op.drop_table("reposition_recommendations")

    op.drop_index("ix_drivers_status", table_name="drivers")
    op.drop_index("ix_drivers_current_zone_id", table_name="drivers")
    op.drop_table("drivers")

    op.drop_index("ix_predictions_zone_id", table_name="predictions")
    op.drop_index("ix_predictions_timestamp", table_name="predictions")
    op.drop_table("predictions")

    op.drop_index("ix_historical_demand_zone_id", table_name="historical_demand")
    op.drop_index("ix_historical_demand_timestamp", table_name="historical_demand")
    op.drop_table("historical_demand")

    op.drop_index("ix_events_zone_id", table_name="events")
    op.drop_index("ix_events_event_datetime", table_name="events")
    op.drop_index("ix_events_category", table_name="events")
    op.drop_table("events")

    op.drop_index("idx_zones_location", table_name="zones")
    op.drop_table("zones")
