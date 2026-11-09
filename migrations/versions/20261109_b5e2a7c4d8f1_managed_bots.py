"""managed hosting: managed_bots table (customer bots hosted on the seller's server)

Revision ID: b5e2a7c4d8f1
Revises: a3f1c8d2e9b4
Create Date: 2026-11-09 12:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b5e2a7c4d8f1'
down_revision: Union[str, None] = 'a3f1c8d2e9b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'managed_bots',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('owner_id', sa.BigInteger(), nullable=True),
        sa.Column('service_id', sa.BigInteger(), nullable=True),
        sa.Column('license_id', sa.BigInteger(), nullable=True),
        sa.Column('slug', sa.String(length=32), nullable=False),
        sa.Column('bot_id', sa.BigInteger(), nullable=True),
        sa.Column('bot_username', sa.String(length=64), nullable=True),
        sa.Column('token_enc', sa.Text(), nullable=False),
        sa.Column('admin_telegram_id', sa.BigInteger(), nullable=False),
        sa.Column('db_name', sa.String(length=64), nullable=False),
        sa.Column('env_enc', sa.Text(), nullable=True),
        sa.Column('license_code', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
        sa.Column('desired', sa.String(length=16), server_default='running', nullable=False),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('last_job_id', sa.String(length=48), nullable=True),
        sa.Column('last_status_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('site_enabled', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
        sa.Column('suspended', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('restarts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['service_id'], ['services.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['license_id'], ['issued_bot_licenses.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('slug'),
    )
    op.create_index('ix_managed_bots_owner_id', 'managed_bots', ['owner_id'])
    op.create_index('ix_managed_bots_service_id', 'managed_bots', ['service_id'])
    op.create_index('ix_managed_bots_bot_id', 'managed_bots', ['bot_id'])
    op.create_index('ix_managed_bots_status', 'managed_bots', ['status'])


def downgrade() -> None:
    op.drop_index('ix_managed_bots_status', table_name='managed_bots')
    op.drop_index('ix_managed_bots_bot_id', table_name='managed_bots')
    op.drop_index('ix_managed_bots_service_id', table_name='managed_bots')
    op.drop_index('ix_managed_bots_owner_id', table_name='managed_bots')
    op.drop_table('managed_bots')
