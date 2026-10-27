"""virtual numbers: login code requests and history

Revision ID: 7c2d9e4f1a6b
Revises: 5b8e3f1c7d2a
Create Date: 2026-10-27 10:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '7c2d9e4f1a6b'
down_revision: Union[str, None] = '5b8e3f1c7d2a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('virtual_orders', sa.Column('code_requested_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('virtual_orders', sa.Column(
        'login_codes', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
        server_default=sa.text("'[]'"), nullable=False,
    ))


def downgrade() -> None:
    op.drop_column('virtual_orders', 'login_codes')
    op.drop_column('virtual_orders', 'code_requested_at')
