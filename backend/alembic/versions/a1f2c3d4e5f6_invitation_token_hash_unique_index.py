"""invitation token_hash unique index

Revision ID: a1f2c3d4e5f6
Revises: 13c850b09803
Create Date: 2026-11-30 00:00:00.000000

Adds a unique index on `invitations.token_hash` so invitation-acceptance
lookups (`SELECT ... WHERE token_hash = :hash`) are both efficient and
collision-safe, mirroring the existing `ix_refresh_tokens_token_hash`
pattern for refresh tokens. No other schema changes -- `memberships`
already has `uq_membership_user_tenant` (from `7c532cb5309f`) enforcing
one membership per (user, tenant), which is what Milestone 4.1 relies on
to reject duplicate memberships.
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'a1f2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = '13c850b09803'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index(
        'ix_invitations_token_hash', 'invitations', ['token_hash'], unique=True
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_invitations_token_hash', table_name='invitations')
