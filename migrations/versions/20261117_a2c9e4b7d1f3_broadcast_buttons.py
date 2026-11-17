"""broadcast: optional inline "glass" buttons attached to every copied message

Lets the admin attach colored deep-link / URL buttons (buy config, account, wallet, …) to a
broadcast, the same way the channel-post composer does. Stored as a JSON list of
{label, color, target|url} objects; an empty list means no buttons.

Revision ID: a2c9e4b7d1f3
Revises: f1b8d3a6c2e9
Create Date: 2026-11-17 00:10:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'a2c9e4b7d1f3'
down_revision: Union[str, None] = 'f1b8d3a6c2e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'broadcasts',
        sa.Column(
            'buttons',
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
            nullable=False,
            server_default='[]',
        ),
    )


def downgrade() -> None:
    op.drop_column('broadcasts', 'buttons')
