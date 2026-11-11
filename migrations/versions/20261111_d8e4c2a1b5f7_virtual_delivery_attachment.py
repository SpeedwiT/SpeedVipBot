"""virtual orders: optional delivery attachment (photo or document)

Lets the admin include a file alongside (or instead of) the delivery text, so a virtual-service
buyer can be handed a screenshot, PDF, archive or any Telegram-supported media right from the
order card. The media type is a short tag (``photo`` / ``document``) so the delivery handler
calls the matching send_* API.

Revision ID: d8e4c2a1b5f7
Revises: c6f3b8d9e0a2
Create Date: 2026-11-11 21:50:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'd8e4c2a1b5f7'
down_revision: Union[str, None] = 'c6f3b8d9e0a2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('virtual_orders', sa.Column('delivery_file_id', sa.String(length=256), nullable=True))
    op.add_column('virtual_orders', sa.Column('delivery_file_type', sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column('virtual_orders', 'delivery_file_type')
    op.drop_column('virtual_orders', 'delivery_file_id')
