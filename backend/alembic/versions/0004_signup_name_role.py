"""Add login_name and role to driver_credentials for driver & Control Centre signup.

Revision ID: 0004_signup_name_role
Revises: 0003_driver_auth_and_responses
Create Date: 2026-12-29 01:35:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_signup_name_role"
down_revision: Union[str, Sequence[str], None] = "0003_driver_auth_and_responses"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        "driver_credentials_driver_id_fkey",
        "driver_credentials",
        type_="foreignkey",
    )
    op.add_column(
        "driver_credentials",
        sa.Column("login_name", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "driver_credentials",
        sa.Column("role", sa.String(length=20), server_default="driver", nullable=False),
    )
    op.create_index(
        "ix_driver_credentials_login_name",
        "driver_credentials",
        ["login_name"],
        unique=True,
    )
    op.create_check_constraint(
        "ck_driver_credentials_valid_role",
        "driver_credentials",
        "role IN ('driver', 'operator')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_driver_credentials_valid_role",
        "driver_credentials",
        type_="check",
    )
    op.drop_index("ix_driver_credentials_login_name", table_name="driver_credentials")
    op.drop_column("driver_credentials", "role")
    op.drop_column("driver_credentials", "login_name")
    op.create_foreign_key(
        "driver_credentials_driver_id_fkey",
        "driver_credentials",
        "drivers",
        ["driver_id"],
        ["id"],
        ondelete="CASCADE",
    )
