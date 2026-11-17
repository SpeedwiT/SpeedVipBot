"""domain TLDs: optional USD prices (register / renew)

Lets the admin price a domain extension in dollars; the Toman price then follows the live USD
rate, exactly like products and bot-license plans. NULL means the TLD keeps its fixed Toman price.

Revision ID: b3d8f2a9c5e1
Revises: a2c9e4b7d1f3
Create Date: 2026-11-17 00:20:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b3d8f2a9c5e1'
down_revision: Union[str, None] = 'a2c9e4b7d1f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('domain_tlds', sa.Column('register_price_usd', sa.Numeric(precision=12, scale=2), nullable=True))
    op.add_column('domain_tlds', sa.Column('renew_price_usd', sa.Numeric(precision=12, scale=2), nullable=True))


def downgrade() -> None:
    op.drop_column('domain_tlds', 'renew_price_usd')
    op.drop_column('domain_tlds', 'register_price_usd')
