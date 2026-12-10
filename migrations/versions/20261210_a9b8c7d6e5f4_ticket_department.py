"""add department column to tickets

Revision ID: a9b8c7d6e5f4
Revises: f7a8b9c0d1e2
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a9b8c7d6e5f4"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def _has_column(name: str) -> bool:
    return name in {row["name"] for row in sa.inspect(op.get_bind()).get_columns("tickets")}


def _has_index(name: str) -> bool:
    return name in {row["name"] for row in sa.inspect(op.get_bind()).get_indexes("tickets")}


def upgrade() -> None:
    if not _has_column("department"):
        op.add_column(
            "tickets",
            sa.Column("department", sa.String(length=32), nullable=False, server_default="general"),
        )
    if not _has_index("ix_tickets_department"):
        op.create_index("ix_tickets_department", "tickets", ["department"])


def downgrade() -> None:
    if _has_index("ix_tickets_department"):
        op.drop_index("ix_tickets_department", table_name="tickets")
    if _has_column("department"):
        op.drop_column("tickets", "department")
