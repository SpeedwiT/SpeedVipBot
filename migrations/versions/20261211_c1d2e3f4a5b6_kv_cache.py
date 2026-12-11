"""add kv_cache table for DbRedis fallback

Revision ID: c1d2e3f4a5b6
Revises: a9b8c7d6e5f4
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c1d2e3f4a5b6"
down_revision = "a9b8c7d6e5f4"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _has_table("kv_cache"):
        op.create_table(
            "kv_cache",
            sa.Column("key", sa.String(length=256), nullable=False),
            sa.Column("value", sa.Text(), server_default="", nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("key", name=op.f("pk_kv_cache")),
        )
        op.create_index(op.f("ix_kv_cache_expires_at"), "kv_cache", ["expires_at"], unique=False)


def downgrade() -> None:
    if _has_table("kv_cache"):
        op.drop_index(op.f("ix_kv_cache_expires_at"), table_name="kv_cache")
        op.drop_table("kv_cache")
