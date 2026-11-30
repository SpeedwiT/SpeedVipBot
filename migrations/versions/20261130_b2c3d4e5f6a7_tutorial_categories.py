"""tutorials: optional category_id (Category kind='tutorial')

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    cols = {c["name"] for c in inspector.get_columns("tutorials")}
    if "category_id" not in cols:
        op.add_column("tutorials", sa.Column("category_id", sa.Integer(), nullable=True))
        op.create_index("ix_tutorials_category_id", "tutorials", ["category_id"])
        op.create_foreign_key(
            "fk_tutorials_category_id_categories",
            "tutorials",
            "categories",
            ["category_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    cols = {c["name"] for c in inspector.get_columns("tutorials")}
    if "category_id" in cols:
        op.drop_constraint("fk_tutorials_category_id_categories", "tutorials", type_="foreignkey")
        op.drop_index("ix_tutorials_category_id", table_name="tutorials")
        op.drop_column("tutorials", "category_id")
