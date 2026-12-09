"""Tools & integrations: connections, tool executions, agent tool keys

Revision ID: c5e6f7a8b9c0
Revises: b4d5e6f7a8b9
Create Date: 2026-12-09 09:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c5e6f7a8b9c0"
down_revision = "b4d5e6f7a8b9"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())
TABLES = ["integration_connections", "tool_executions"]


def _ts(name, nullable=False, default=True):
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=nullable,
        server_default=sa.func.now() if default else None,
    )


def upgrade() -> None:
    op.create_table(
        "integration_connections",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("tenant_id", UUID, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("auth_type", sa.String(32), nullable=False),
        sa.Column("encrypted_credentials", sa.Text(), nullable=False),
        sa.Column("secret_hint", sa.String(16), nullable=True),
        sa.Column("config", JSONB, nullable=False, server_default="{}"),
        sa.Column("scopes", JSONB, nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        _ts("expires_at", True, False),
        _ts("last_checked_at", True, False),
        sa.Column("last_check_ok", sa.Boolean(), nullable=True),
        sa.Column("last_check_message", sa.String(500), nullable=True),
        _ts("rotated_at", True, False),
        _ts("revoked_at", True, False),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_integration_connections_tenant", "integration_connections", ["tenant_id", "provider"])
    op.create_index(
        "uq_integration_connection_name", "integration_connections", ["tenant_id", "name"],
        unique=True, postgresql_where=sa.text("status <> 'revoked'"),
    )

    op.create_table(
        "tool_executions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("tenant_id", UUID, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tool_key", sa.String(128), nullable=False),
        sa.Column("tool_version", sa.String(32), nullable=False),
        sa.Column("call_key", sa.String(255), nullable=True),
        sa.Column("agent_id", UUID, nullable=True),
        sa.Column("agent_execution_id", UUID, sa.ForeignKey("agent_executions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("workflow_execution_id", UUID, sa.ForeignKey("workflow_executions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("node_id", sa.String(128), nullable=True),
        sa.Column("step_index", sa.Integer(), nullable=True),
        sa.Column("connection_id", UUID, nullable=True),
        sa.Column("user_id", UUID, nullable=True),
        sa.Column("approval_id", UUID, nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="running"),
        sa.Column("args_hash", sa.String(64), nullable=True),
        sa.Column("input_meta", JSONB, nullable=False, server_default="{}"),
        sa.Column("output_meta", JSONB, nullable=False, server_default="{}"),
        sa.Column("error_code", sa.String(48), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        _ts("started_at", True, False),
        _ts("completed_at", True, False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_tool_executions_tenant_created", "tool_executions", ["tenant_id", "created_at"])
    op.create_index("ix_tool_executions_workflow_execution", "tool_executions", ["workflow_execution_id"])
    op.create_index("ix_tool_executions_agent_execution", "tool_executions", ["agent_execution_id"])
    op.create_index(
        "uq_tool_executions_call_key", "tool_executions", ["tenant_id", "call_key"],
        unique=True, postgresql_where=sa.text("call_key IS NOT NULL"),
    )

    # agent_tools: registry key replaces the unused UUID placeholder.
    op.alter_column("agent_tools", "tool_id", nullable=True)
    op.add_column("agent_tools", sa.Column("tool_key", sa.String(128), nullable=True))
    op.drop_constraint("uq_agent_version_tool", "agent_tools", type_="unique")
    op.create_unique_constraint("uq_agent_version_tool_key", "agent_tools", ["agent_version_id", "tool_key"])

    op.add_column("agent_executions", sa.Column("node_id", sa.String(128), nullable=True))
    op.add_column("agent_executions", sa.Column("transcript", JSONB, nullable=True))

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid) "
            "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true)::uuid)"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
    op.drop_column("agent_executions", "transcript")
    op.drop_column("agent_executions", "node_id")
    op.drop_constraint("uq_agent_version_tool_key", "agent_tools", type_="unique")
    op.drop_column("agent_tools", "tool_key")
    op.execute("DELETE FROM agent_tools WHERE tool_id IS NULL")
    op.create_unique_constraint("uq_agent_version_tool", "agent_tools", ["agent_version_id", "tool_id"])
    op.alter_column("agent_tools", "tool_id", nullable=False)
