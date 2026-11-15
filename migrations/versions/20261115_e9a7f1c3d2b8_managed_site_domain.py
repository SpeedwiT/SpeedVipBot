"""managed bots: per-tenant website domain and certificate state

A hosted (managed) bot now gets its own SpeedShop website on the provider's server, reached on its
own domain through a shared reverse proxy that obtains a Let's Encrypt certificate per tenant.
These columns store what the tenant asked for and what the provider's agent reported back, so both
the tenant's own panel and the seller's vendor card can show the live state.

Revision ID: e9a7f1c3d2b8
Revises: d8e4c2a1b5f7
Create Date: 2026-11-15 10:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'e9a7f1c3d2b8'
down_revision: Union[str, None] = 'd8e4c2a1b5f7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('managed_bots', sa.Column('site_domain', sa.String(length=253), nullable=True))
    # cert state the agent reported: "" | pending | ok | internal | none | error
    op.add_column('managed_bots', sa.Column('site_state', sa.String(length=16), nullable=False,
                                            server_default=''))
    op.add_column('managed_bots', sa.Column('site_message', sa.Text(), nullable=True))
    op.add_column('managed_bots', sa.Column('site_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('managed_bots', 'site_at')
    op.drop_column('managed_bots', 'site_message')
    op.drop_column('managed_bots', 'site_state')
    op.drop_column('managed_bots', 'site_domain')
