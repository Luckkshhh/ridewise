"""Move Control Centre accounts into controller_credentials.

Revision ID: 0005_controller_credentials
Revises: 0004_signup_name_role
Create Date: 2026-12-29 08:15:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005_controller_credentials"
down_revision: Union[str, Sequence[str], None] = "0004_signup_name_role"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "controller_credentials",
        sa.Column("controller_id", sa.String(length=32), nullable=False),
        sa.Column("login_name", sa.String(length=100), nullable=True),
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
        sa.PrimaryKeyConstraint("controller_id"),
    )
    op.create_index(
        "ix_controller_credentials_login_name",
        "controller_credentials",
        ["login_name"],
        unique=True,
    )
    op.execute(
        """
        INSERT INTO controller_credentials
            (controller_id, login_name, pin_hash, last_login_at, updated_at)
        SELECT
            'KA-C' || lpad(row_number() OVER (ORDER BY driver_id)::text, 3, '0'),
            login_name,
            pin_hash,
            last_login_at,
            updated_at
        FROM driver_credentials
        WHERE role = 'operator'
        """
    )
    op.execute("DELETE FROM driver_credentials WHERE role = 'operator'")
    op.drop_constraint(
        "ck_driver_credentials_valid_role",
        "driver_credentials",
        type_="check",
    )
    op.drop_column("driver_credentials", "role")


def downgrade() -> None:
    op.add_column(
        "driver_credentials",
        sa.Column("role", sa.String(length=20), server_default="driver", nullable=False),
    )
    op.create_check_constraint(
        "ck_driver_credentials_valid_role",
        "driver_credentials",
        "role IN ('driver', 'operator')",
    )
    op.execute(
        """
        INSERT INTO driver_credentials
            (driver_id, login_name, role, pin_hash, last_login_at, updated_at)
        SELECT
            controller_id,
            login_name,
            'operator',
            pin_hash,
            last_login_at,
            updated_at
        FROM controller_credentials
        """
    )
    op.drop_index("ix_controller_credentials_login_name", table_name="controller_credentials")
    op.drop_table("controller_credentials")
