"""email + password sign-in: the lockout columns on `web_identities`

The KARA SuperApp can sign in with an email address and a password instead of an SMS code.
The password hash already lives on `web_identities` (the website's email accounts); this
migration adds the two columns the app's failed-attempt lockout needs.

Revision ID: e5b7c9d1f3a2
Revises: d4a6b8c0e2f1
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e5b7c9d1f3a2"
down_revision = "d4a6b8c0e2f1"
branch_labels = None
depends_on = None


def _has_column(name: str) -> bool:
    return name in {row["name"] for row in sa.inspect(op.get_bind()).get_columns("web_identities")}


def upgrade() -> None:
    if not _has_column("failed_attempts"):
        op.add_column(
            "web_identities",
            sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
        )
    if not _has_column("locked_until"):
        op.add_column("web_identities", sa.Column("locked_until", sa.DateTime(timezone=True)))


def downgrade() -> None:
    if _has_column("locked_until"):
        op.drop_column("web_identities", "locked_until")
    if _has_column("failed_attempts"):
        op.drop_column("web_identities", "failed_attempts")
