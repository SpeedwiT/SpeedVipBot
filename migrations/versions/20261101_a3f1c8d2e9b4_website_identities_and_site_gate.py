"""website: web_identities table + per-license site gate + customer site flag

Revision ID: a3f1c8d2e9b4
Revises: 7c2d9e4f1a6b
Create Date: 2026-11-01 10:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a3f1c8d2e9b4'
down_revision: Union[str, None] = '7c2d9e4f1a6b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'web_identities',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('provider', sa.String(length=16), nullable=False),
        sa.Column('subject', sa.String(length=256), nullable=False),
        sa.Column('email', sa.String(length=256), nullable=True),
        sa.Column('password_hash', sa.String(length=256), nullable=True),
        sa.Column('display_name', sa.String(length=256), nullable=True),
        sa.Column('avatar_url', sa.String(length=512), nullable=True),
        sa.Column('is_admin', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
        sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_web_identities_user_id_users'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_web_identities')),
    )
    op.create_index(op.f('ix_web_identities_user_id'), 'web_identities', ['user_id'], unique=False)
    op.create_index(op.f('ix_web_identities_email'), 'web_identities', ['email'], unique=False)
    op.create_unique_constraint(
        op.f('uq_web_identities_provider'), 'web_identities', ['provider', 'subject']
    )
    # Seller side: which issued license is allowed to run the website.
    op.add_column(
        'issued_bot_licenses',
        sa.Column('site_enabled', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
    )


def downgrade() -> None:
    op.drop_column('issued_bot_licenses', 'site_enabled')
    op.drop_constraint(op.f('uq_web_identities_provider'), 'web_identities', type_='unique')
    op.drop_index(op.f('ix_web_identities_email'), table_name='web_identities')
    op.drop_index(op.f('ix_web_identities_user_id'), table_name='web_identities')
    op.drop_table('web_identities')
