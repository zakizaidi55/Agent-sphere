"""create identity and tenancy tables

Revision ID: 7c532cb5309f
Revises: 19bb722d6b0f
Create Date: 2026-11-27 17:02:57.953572

NOTE: This migration also repoints `workflows.tenant_id` /
`workflow_versions.tenant_id` from a free-form VARCHAR to a real UUID
foreign key into the new `tenants` table (and `created_by` to a UUID FK
into `users`). Pre-existing workflow rows used arbitrary string tenant
ids (e.g. "dev-tenant") that cannot be cast to a tenant UUID, so this
migration truncates `workflows`/`workflow_versions` first. This is a
one-time reset of local/dev data only -- there is no production data at
this stage of the project.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '7c532cb5309f'
down_revision: Union[str, Sequence[str], None] = '19bb722d6b0f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('permissions',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('resource', sa.String(length=64), nullable=False),
    sa.Column('action', sa.String(length=64), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('tenants',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('slug', sa.String(length=128), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('status', sa.Enum('active', 'suspended', 'archived', name='tenant_status'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('slug')
    )
    op.create_table('users',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('first_name', sa.String(length=128), nullable=True),
    sa.Column('last_name', sa.String(length=128), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('is_verified', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_table('audit_logs',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=True),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('action', sa.String(length=128), nullable=False),
    sa.Column('resource_type', sa.String(length=64), nullable=False),
    sa.Column('resource_id', sa.String(length=128), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('ip_address', postgresql.INET(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_audit_logs_tenant_id', 'audit_logs', ['tenant_id'], unique=False)
    op.create_table('refresh_tokens',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('token_hash', sa.String(length=255), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('roles',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=True),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('is_system', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_roles_tenant_id', 'roles', ['tenant_id'], unique=False)
    # Partial unique indexes: platform roles (tenant_id IS NULL) must have
    # globally unique names; tenant roles must be unique per tenant. A
    # single UniqueConstraint can't express "NULL values share a
    # uniqueness domain", hence two partial indexes instead.
    op.execute(
        "CREATE UNIQUE INDEX uq_roles_platform_name ON roles (name) "
        "WHERE tenant_id IS NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_roles_tenant_name ON roles (tenant_id, name) "
        "WHERE tenant_id IS NOT NULL"
    )
    op.create_table('invitations',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('role_id', sa.UUID(), nullable=False),
    sa.Column('token_hash', sa.String(length=255), nullable=False),
    sa.Column('invited_by', sa.UUID(), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('status', sa.Enum('pending', 'accepted', 'expired', 'revoked', name='invitation_status'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['invited_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['role_id'], ['roles.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_invitations_tenant_id', 'invitations', ['tenant_id'], unique=False)
    op.create_table('memberships',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('role_id', sa.UUID(), nullable=False),
    sa.Column('status', sa.Enum('active', 'invited', 'suspended', name='membership_status'), nullable=False),
    sa.Column('joined_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['role_id'], ['roles.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'tenant_id', name='uq_membership_user_tenant')
    )
    op.create_index('ix_memberships_tenant_id', 'memberships', ['tenant_id'], unique=False)
    op.create_table('role_permissions',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('role_id', sa.UUID(), nullable=False),
    sa.Column('permission_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['permission_id'], ['permissions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['role_id'], ['roles.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('role_id', 'permission_id', name='uq_role_permission')
    )

    # One-time dev reset: existing workflow rows carry string tenant ids
    # that predate the Tenant/User model and cannot be cast to UUID.
    op.execute("TRUNCATE TABLE workflow_versions, workflows RESTART IDENTITY CASCADE")

    op.alter_column('workflow_versions', 'tenant_id',
               existing_type=sa.VARCHAR(length=64),
               type_=sa.UUID(),
               postgresql_using='tenant_id::uuid',
               existing_nullable=False)
    op.alter_column('workflow_versions', 'created_by',
               existing_type=sa.VARCHAR(length=128),
               type_=sa.UUID(),
               postgresql_using='created_by::uuid',
               nullable=True)
    op.create_foreign_key('fk_workflow_versions_tenant_id_tenants', 'workflow_versions', 'tenants', ['tenant_id'], ['id'], ondelete='CASCADE')
    op.create_foreign_key('fk_workflow_versions_created_by_users', 'workflow_versions', 'users', ['created_by'], ['id'], ondelete='SET NULL')
    op.alter_column('workflows', 'tenant_id',
               existing_type=sa.VARCHAR(length=64),
               type_=sa.UUID(),
               postgresql_using='tenant_id::uuid',
               existing_nullable=False)
    op.alter_column('workflows', 'created_by',
               existing_type=sa.VARCHAR(length=128),
               type_=sa.UUID(),
               postgresql_using='created_by::uuid',
               nullable=True)
    op.create_foreign_key('fk_workflows_created_by_users', 'workflows', 'users', ['created_by'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('fk_workflows_tenant_id_tenants', 'workflows', 'tenants', ['tenant_id'], ['id'], ondelete='CASCADE')


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('fk_workflows_tenant_id_tenants', 'workflows', type_='foreignkey')
    op.drop_constraint('fk_workflows_created_by_users', 'workflows', type_='foreignkey')
    op.alter_column('workflows', 'created_by',
               existing_type=sa.UUID(),
               type_=sa.VARCHAR(length=128),
               nullable=False)
    op.alter_column('workflows', 'tenant_id',
               existing_type=sa.UUID(),
               type_=sa.VARCHAR(length=64),
               existing_nullable=False)
    op.drop_constraint('fk_workflow_versions_created_by_users', 'workflow_versions', type_='foreignkey')
    op.drop_constraint('fk_workflow_versions_tenant_id_tenants', 'workflow_versions', type_='foreignkey')
    op.alter_column('workflow_versions', 'created_by',
               existing_type=sa.UUID(),
               type_=sa.VARCHAR(length=128),
               nullable=False)
    op.alter_column('workflow_versions', 'tenant_id',
               existing_type=sa.UUID(),
               type_=sa.VARCHAR(length=64),
               existing_nullable=False)
    op.drop_table('role_permissions')
    op.drop_index('ix_memberships_tenant_id', table_name='memberships')
    op.drop_table('memberships')
    op.drop_index('ix_invitations_tenant_id', table_name='invitations')
    op.drop_table('invitations')
    op.execute("DROP INDEX IF EXISTS uq_roles_tenant_name")
    op.execute("DROP INDEX IF EXISTS uq_roles_platform_name")
    op.drop_index('ix_roles_tenant_id', table_name='roles')
    op.drop_table('roles')
    op.drop_table('refresh_tokens')
    op.drop_index('ix_audit_logs_tenant_id', table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_table('users')
    op.drop_table('tenants')
    op.drop_table('permissions')
