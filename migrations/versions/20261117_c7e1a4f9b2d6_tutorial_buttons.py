"""tutorials: optional inline "glass" buttons

Lets the admin attach colored deep-link / URL buttons (buy config, wallet, a product section, or any
external link) under a tutorial's content, the same way the channel-post and broadcast composers do.
Stored as a JSON list of {label, color, target|url}; an empty list means no buttons.

Revision ID: c7e1a4f9b2d6
Revises: b3d8f2a9c5e1
Create Date: 2026-11-17 00:40:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'c7e1a4f9b2d6'
down_revision: Union[str, None] = 'b3d8f2a9c5e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'tutorials',
        sa.Column(
            'buttons',
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
            nullable=False,
            server_default='[]',
        ),
    )


def downgrade() -> None:
    op.drop_column('tutorials', 'buttons')
