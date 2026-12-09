"""Triggers and automation: workflow_triggers, trigger_runs, webhook_deliveries

Revision ID: a3c4d5e6f7a8
Revises: f9b1c2d3e4f5
Create Date: 2026-12-08 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a3c4d5e6f7a8"
down_revision = "f9b1c2d3e4f5"
branch_labels = None
depends_on = None

TABLES = ["workflow_triggers", "trigger_runs", "webhook_deliveries"]


def _uuid_pk():
    return sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True)


def _tenant_fk():
    return sa.Column(
        "tenant_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "workflow_triggers",
        _uuid_pk(),
        _tenant_fk(),
        sa.Column(
            "workflow_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workflows.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_id", sa.String(128), nullable=True),
        sa.Column("trigger_type", sa.String(16), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="active"),
        sa.Column("disabled_reason", sa.String(64), nullable=True),
        sa.Column(
            "config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_status", sa.String(32), nullable=True),
        sa.Column("last_execution_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("run_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("public_id", sa.String(48), nullable=True),
        sa.Column("secret_encrypted", sa.Text(), nullable=True),
        sa.Column("previous_secret_encrypted", sa.Text(), nullable=True),
        sa.Column("previous_secret_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("secret_rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("trigger_type IN ('schedule','webhook','event')", name="ck_trigger_type"),
        sa.CheckConstraint(
            "state IN ('active','paused','disabled','completed')", name="ck_trigger_state"
        ),
    )
    op.create_index("ix_workflow_triggers_tenant_id", "workflow_triggers", ["tenant_id"])
    op.create_index("ix_workflow_triggers_workflow_id", "workflow_triggers", ["workflow_id"])
    op.create_index(
        "ix_workflow_triggers_due",
        "workflow_triggers",
        ["next_run_at"],
        postgresql_where=sa.text("trigger_type = 'schedule' AND state = 'active'"),
    )
    op.create_index(
        "uq_workflow_triggers_node",
        "workflow_triggers",
        ["workflow_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("node_id IS NOT NULL"),
    )
    op.create_index("uq_workflow_triggers_public_id", "workflow_triggers", ["public_id"], unique=True)

    op.create_table(
        "trigger_runs",
        _uuid_pk(),
        _tenant_fk(),
        sa.Column(
            "trigger_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workflow_triggers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workflow_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workflows.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("execution_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("trigger_id", "idempotency_key", name="uq_trigger_run_key"),
    )
    op.create_index("ix_trigger_runs_tenant_id", "trigger_runs", ["tenant_id"])
    op.create_index("ix_trigger_runs_trigger_id_created", "trigger_runs", ["trigger_id", "created_at"])
    op.create_index("ix_trigger_runs_execution_id", "trigger_runs", ["execution_id"])

    op.create_table(
        "webhook_deliveries",
        _uuid_pk(),
        _tenant_fk(),
        sa.Column(
            "trigger_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workflow_triggers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("method", sa.String(8), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=True),
        sa.Column("signature_hash", sa.String(64), nullable=True),
        sa.Column("source_ip", sa.String(64), nullable=True),
        sa.Column(
            "headers",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("body_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("payload_preview", sa.Text(), nullable=True),
        sa.Column("execution_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_webhook_deliveries_tenant_id", "webhook_deliveries", ["tenant_id"])
    op.create_index(
        "ix_webhook_deliveries_trigger_received", "webhook_deliveries", ["trigger_id", "received_at"]
    )
    op.create_index(
        "uq_webhook_deliveries_idempotency",
        "webhook_deliveries",
        ["trigger_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL AND outcome = 'accepted'"),
    )
    op.create_index(
        "uq_webhook_deliveries_signature",
        "webhook_deliveries",
        ["trigger_id", "signature_hash"],
        unique=True,
        postgresql_where=sa.text("signature_hash IS NOT NULL AND outcome = 'accepted'"),
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid) "
            "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true)::uuid)"
        )

    # Public webhook ingress knows only the opaque public_id. This narrow
    # SECURITY DEFINER function is the *only* way the RLS-restricted app
    # role can resolve public_id -> (tenant, trigger) before a tenant
    # context exists. It exposes no other columns and only active webhooks.
    op.execute(
        """
        CREATE FUNCTION resolve_webhook_trigger(p_public_id text)
        RETURNS TABLE (trigger_id uuid, tenant_id uuid)
        LANGUAGE sql SECURITY DEFINER STABLE
        SET search_path = public
        AS $$
            SELECT t.id, t.tenant_id FROM workflow_triggers t
            WHERE t.public_id = p_public_id AND t.trigger_type = 'webhook'
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION resolve_webhook_trigger(text) FROM PUBLIC")
    op.execute(
        """
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agentsphere_app') THEN
            GRANT EXECUTE ON FUNCTION resolve_webhook_trigger(text) TO agentsphere_app;
          END IF;
        END $$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS resolve_webhook_trigger(text)")
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
