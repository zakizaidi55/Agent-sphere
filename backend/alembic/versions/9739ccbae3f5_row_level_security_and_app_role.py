"""row level security and app role

Revision ID: 9739ccbae3f5
Revises: 7c532cb5309f
Create Date: 2026-11-27 17:20:00.000000

Creates a dedicated, non-superuser PostgreSQL role (`agentsphere_app`) for
all runtime application connections, and enables + forces row-level
security on every tenant-owned table. Policies compare each row's
`tenant_id` against the transaction-local `app.current_tenant_id` setting,
which `app.core.tenant_context.get_tenant_context` populates via
`set_config(..., true)` only after validating a real, active Membership
row -- see docs/security.md for the full design rationale.
"""
from typing import Sequence, Union

from alembic import op

from app.core.config import get_settings

# revision identifiers, used by Alembic.
revision: str = '9739ccbae3f5'
down_revision: Union[str, Sequence[str], None] = '7c532cb5309f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "agentsphere_app"

# Tables owned by a single tenant; RLS compares `tenant_id` against the
# transaction-local `app.current_tenant_id` setting.
_SIMPLE_TENANT_TABLES = ["workflows", "workflow_versions", "invitations", "audit_logs"]

_TENANT_POLICY_SQL = (
    "CREATE POLICY tenant_isolation ON {table} "
    "USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid) "
    "WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)"
)


def upgrade() -> None:
    password = get_settings().app_db_password.replace("'", "''")

    # Idempotent role creation: a fresh dev database won't have this role
    # yet, but re-running migrations against an existing database must not
    # fail with "role already exists".
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} LOGIN PASSWORD '{password}'
                    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
            END IF;
        END
        $$;
        """
    )

    op.execute(f"GRANT CONNECT ON DATABASE {op.get_bind().engine.url.database} TO {APP_ROLE}")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    )

    # --- tenant-owned tables with a simple, non-nullable tenant_id ---
    for table in _SIMPLE_TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(_TENANT_POLICY_SQL.format(table=table))

    # --- roles: platform roles (tenant_id IS NULL) are visible to every
    # tenant; tenant-scoped roles are restricted to their own tenant. Not
    # written by the app role in milestone 2 (seeding runs as the admin
    # role), so no WITH CHECK beyond the USING clause is required yet.
    op.execute("ALTER TABLE roles ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE roles FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON roles USING ("
        "tenant_id IS NULL OR "
        "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
        ")"
    )

    # --- memberships: tenant-scoped like the tables above, but a user
    # must also be able to discover *their own* memberships across all
    # tenants before any tenant context has been established (e.g. to
    # list which organizations they belong to).
    op.execute("ALTER TABLE memberships ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE memberships FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON memberships USING ("
        "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid "
        "OR user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"
        ") WITH CHECK ("
        "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
        ")"
    )

    # users/tenants/permissions/role_permissions/refresh_tokens are global
    # (not tenant-owned) and are intentionally left without RLS policies;
    # access to them is mediated entirely through application logic and
    # the Membership table. See docs/security.md.


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON memberships")
    op.execute("ALTER TABLE memberships NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE memberships DISABLE ROW LEVEL SECURITY")

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON roles")
    op.execute("ALTER TABLE roles NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE roles DISABLE ROW LEVEL SECURITY")

    for table in reversed(_SIMPLE_TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_ROLE}"
    )
    op.execute(f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE CONNECT ON DATABASE {op.get_bind().engine.url.database} FROM {APP_ROLE}")
    op.execute(f"DROP ROLE IF EXISTS {APP_ROLE}")
