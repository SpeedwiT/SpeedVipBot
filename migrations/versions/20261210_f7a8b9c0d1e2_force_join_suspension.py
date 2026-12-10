"""force_join_suspended flags on users and services

Revision ID: f7a8b9c0d1e2
Revises: e5b7c9d1f3a2
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f7a8b9c0d1e2"
down_revision = "e5b7c9d1f3a2"
branch_labels = None
depends_on = None


def _has_column(table: str, name: str) -> bool:
    return name in {row["name"] for row in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _has_column("users", "force_join_suspended"):
        op.add_column(
            "users",
            sa.Column("force_join_suspended", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
        )
    if not _has_column("services", "force_join_suspended"):
        op.add_column(
            "services",
            sa.Column("force_join_suspended", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
        )


def downgrade() -> None:
    if _has_column("services", "force_join_suspended"):
        op.drop_column("services", "force_join_suspended")
    if _has_column("users", "force_join_suspended"):
        op.drop_column("users", "force_join_suspended")
