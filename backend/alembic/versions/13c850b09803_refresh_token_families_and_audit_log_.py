"""refresh token families and audit log rls fix

Revision ID: 13c850b09803
Revises: fb6ca7545475
Create Date: 2026-11-29 01:13:53.021256

Also fixes the `audit_logs` RLS policy: the original policy
(`tenant_id = current_setting(...)::uuid`) silently rejects INSERT/SELECT
of platform-level rows (`tenant_id IS NULL`, e.g. login/registration
events that happen before any tenant context exists) because `NULL = x`
is never true in SQL -- under FORCE ROW LEVEL SECURITY those rows could
never be written by the restricted `agentsphere_app` role. This mirrors
the `roles` table's existing `tenant_id IS NULL OR ...` pattern.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '13c850b09803'
down_revision: Union[str, Sequence[str], None] = 'fb6ca7545475'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('refresh_tokens', sa.Column('family_id', sa.UUID(), nullable=False))
    op.create_index('ix_refresh_tokens_family_id', 'refresh_tokens', ['family_id'], unique=False)
    op.create_index('ix_refresh_tokens_token_hash', 'refresh_tokens', ['token_hash'], unique=True)
    # NOTE: autogenerate also proposed dropping `uq_roles_platform_name` /
    # `uq_roles_tenant_name` here -- that's a false positive (those are
    # raw-SQL partial indexes from 7c532cb5309f that SQLAlchemy's metadata
    # doesn't know about). Intentionally omitted.

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON audit_logs")
    op.execute(
        "CREATE POLICY tenant_isolation ON audit_logs USING ("
        "tenant_id IS NULL OR "
        "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
        ") WITH CHECK ("
        "tenant_id IS NULL OR "
        "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
        ")"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON audit_logs")
    op.execute(
        "CREATE POLICY tenant_isolation ON audit_logs "
        "USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid) "
        "WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)"
    )

    op.drop_index('ix_refresh_tokens_token_hash', table_name='refresh_tokens')
    op.drop_index('ix_refresh_tokens_family_id', table_name='refresh_tokens')
    op.drop_column('refresh_tokens', 'family_id')
