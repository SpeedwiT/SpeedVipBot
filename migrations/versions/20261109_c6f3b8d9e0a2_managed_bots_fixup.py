"""managed hosting: add env_enc/license_code and widen ids (fixup for early adopters)

An earlier revision of b5e2a7c4d8f1 shipped without env_enc/license_code and with 32-bit ids. Anyone
who applied that version has those columns missing, so this migration adds them idempotently (and
widens the ids). On a fresh install the columns already exist, so every statement is a safe no-op.

Revision ID: c6f3b8d9e0a2
Revises: b5e2a7c4d8f1
Create Date: 2026-11-09 14:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op

revision: str = 'c6f3b8d9e0a2'
down_revision: Union[str, None] = 'b5e2a7c4d8f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE managed_bots ADD COLUMN IF NOT EXISTS env_enc TEXT")
    op.execute("ALTER TABLE managed_bots ADD COLUMN IF NOT EXISTS license_code TEXT")
    op.execute("ALTER TABLE managed_bots ALTER COLUMN id TYPE BIGINT")
    op.execute("ALTER TABLE managed_bots ALTER COLUMN service_id TYPE BIGINT")
    op.execute("ALTER TABLE managed_bots ALTER COLUMN license_id TYPE BIGINT")


def downgrade() -> None:
    # env_enc/license_code belong to the base table; leave them. Nothing to undo here.
    pass
