"""card verifications (KYC for large card-to-card top-ups)

Revision ID: 5b8e3f1c7d2a
Revises: 9db2121909b0
Create Date: 2026-10-26 16:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '5b8e3f1c7d2a'
down_revision: Union[str, None] = '9db2121909b0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('card_verifications',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('phone', sa.String(length=20), nullable=False),
    sa.Column('card_number_enc', sa.Text(), nullable=False),
    sa.Column('card_last4', sa.String(length=4), nullable=False),
    sa.Column('photo_file_id', sa.String(length=256), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('reject_reason', sa.Text(), nullable=True),
    sa.Column('reviewed_by', sa.BigInteger(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_card_verifications_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_card_verifications'))
    )
    op.create_index(op.f('ix_card_verifications_user_id'), 'card_verifications', ['user_id'], unique=False)
    op.create_index(op.f('ix_card_verifications_status'), 'card_verifications', ['status'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_card_verifications_status'), table_name='card_verifications')
    op.drop_index(op.f('ix_card_verifications_user_id'), table_name='card_verifications')
    op.drop_table('card_verifications')
