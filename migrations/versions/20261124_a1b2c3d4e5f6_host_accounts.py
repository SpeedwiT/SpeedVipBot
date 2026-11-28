"""host_accounts: web-hosting delivery table (cPanel/DirectAdmin/Plesk)

Revision ID: a1b2c3d4e5f6
Revises: f1b8d3a6c2e9
Create Date: 2026-11-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a1b2c3d4e5f6"
down_revision = "f1b8d3a6c2e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if "host_accounts" not in inspector.get_table_names():
        op.create_table(
            "host_accounts",
            sa.Column("service_id", sa.Integer(), nullable=False),
            sa.Column("panel_url", sa.String(256), nullable=True),
            sa.Column("username", sa.String(128), nullable=True),
            sa.Column("password_enc", sa.Text(), nullable=True),
            sa.Column("domain", sa.String(253), nullable=True),
            sa.Column("specs", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("admin_note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["service_id"], ["services.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("service_id"),
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if "host_accounts" in inspector.get_table_names():
        op.drop_table("host_accounts")
