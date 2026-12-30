"""Add driver_credentials and driver_responses tables for frontend auth & offers.

Revision ID: 0003_driver_auth_and_responses
Revises: 0002_csv_schema_compatibility
Create Date: 2026-12-29 01:15:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_driver_auth_and_responses"
down_revision: Union[str, Sequence[str], None] = "0002_csv_schema_compatibility"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "driver_credentials",
        sa.Column("driver_id", sa.String(length=32), nullable=False),
        sa.Column("pin_hash", sa.String(length=128), nullable=False),
        sa.Column(
            "last_login_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["driver_id"], ["drivers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("driver_id"),
    )

    op.create_table(
        "driver_responses",
        sa.Column("driver_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("destination_zone_id", sa.String(length=32), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('accepted', 'declined', 'completed', 'pending')",
            name="ck_driver_responses_valid_status",
        ),
        sa.ForeignKeyConstraint(["destination_zone_id"], ["zones.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["driver_id"], ["drivers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("driver_id"),
    )
    op.create_index("ix_driver_responses_status", "driver_responses", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_driver_responses_status", table_name="driver_responses")
    op.drop_table("driver_responses")
    op.drop_table("driver_credentials")
