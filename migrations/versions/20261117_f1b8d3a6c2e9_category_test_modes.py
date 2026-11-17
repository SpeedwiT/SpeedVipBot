"""category test_modes: restrict which protocols a test account may use

On Nova panels a category can serve several protocols (Xray / OpenVPN / WireGuard).
``test_modes`` lets the admin limit the free-test account to a subset of them, so the
protocol picker only offers what was enabled (e.g. only V2Ray). An empty list keeps the
old behaviour: every protocol the panel supports is offered.

Revision ID: f1b8d3a6c2e9
Revises: e9a7f1c3d2b8
Create Date: 2026-11-17 00:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'f1b8d3a6c2e9'
down_revision: Union[str, None] = 'e9a7f1c3d2b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'categories',
        sa.Column(
            'test_modes',
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
            nullable=False,
            server_default='[]',
        ),
    )


def downgrade() -> None:
    op.drop_column('categories', 'test_modes')
