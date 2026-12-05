"""merge the two migration heads

The KARA mobile tables migration (`b7e9c2d4f1a3`) and the tutorial-buttons
migration (`c7e1a4f9b2d6`) were both branched off `a1b2c3d4e5f6`, which left
Alembic with two heads. `alembic upgrade head` fails on a multiple-heads
error, so the server install could never complete. This merge revision joins
the two branches into a single linear history.

Revision ID: d4a6b8c0e2f1
Revises: c7e1a4f9b2d6, b7e9c2d4f1a3
Create Date: 2026-12-05
"""

from __future__ import annotations

revision = "d4a6b8c0e2f1"
down_revision = ("c7e1a4f9b2d6", "b7e9c2d4f1a3")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Nothing to do — the merge only stitches the two histories together."""


def downgrade() -> None:
    """Nothing to do — the merge only stitches the two histories together."""
