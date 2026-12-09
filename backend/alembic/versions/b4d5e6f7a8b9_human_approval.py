"""Human approval: requests, history, notifications, LangGraph checkpoints

Revision ID: b4d5e6f7a8b9
Revises: a3c4d5e6f7a8
Create Date: 2026-12-08 18:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "b4d5e6f7a8b9"
down_revision = "a3c4d5e6f7a8"
branch_labels = None
depends_on = None

TABLES = [
    "approval_requests",
    "approval_events",
    "notification_outbox",
    "notifications",
    "workflow_checkpoints",
    "workflow_checkpoint_blobs",
    "workflow_checkpoint_writes",
]

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())


def _tenant():
    return sa.Column("tenant_id", UUID, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)


def _exec():
    return sa.Column(
        "execution_id", UUID, sa.ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False
    )


def _ts(name, nullable=False, default=True):
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.func.now() if default else None,
    )


def upgrade() -> None:
    op.execute("ALTER TYPE execution_status ADD VALUE IF NOT EXISTS 'waiting_approval'")
    op.execute("ALTER TYPE node_execution_status ADD VALUE IF NOT EXISTS 'waiting'")

    op.create_table(
        "approval_requests",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("workflow_id", UUID, sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False),
        _exec(),
        sa.Column("node_id", sa.String(128), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("context", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("requested_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("assigned_user_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("assigned_roles", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("required_approvals", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("allow_self_approval", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("on_expire", sa.String(16), nullable=False, server_default="reject"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expiring_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("execution_id", "node_id", "attempt", name="uq_approval_node_attempt"),
        sa.CheckConstraint(
            "status IN ('pending','approved','rejected','cancelled','expired')", name="ck_approval_status"
        ),
    )
    op.create_index("ix_approval_requests_tenant_status", "approval_requests", ["tenant_id", "status"])
    op.create_index("ix_approval_requests_execution_id", "approval_requests", ["execution_id"])
    op.create_index(
        "ix_approval_requests_due",
        "approval_requests",
        ["due_at"],
        postgresql_where=sa.text("status = 'pending' AND due_at IS NOT NULL"),
    )

    op.create_table(
        "approval_events",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column(
            "approval_id", UUID, sa.ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("data", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at"),
    )
    op.create_index("ix_approval_events_approval_id", "approval_events", ["approval_id", "created_at"])
    op.create_index("ix_approval_events_tenant_id", "approval_events", ["tenant_id"])
    op.create_index(
        "uq_approval_events_one_decision",
        "approval_events",
        ["approval_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("event_type IN ('approve','reject')"),
    )

    op.create_table(
        "notification_outbox",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column(
            "approval_id", UUID, sa.ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column("payload", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at"),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.create_index("ix_notification_outbox_tenant_id", "notification_outbox", ["tenant_id"])
    op.create_index(
        "ix_notification_outbox_pending",
        "notification_outbox",
        ["created_at"],
        postgresql_where=sa.text("processed_at IS NULL"),
    )

    op.create_table(
        "notifications",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "outbox_id", UUID, sa.ForeignKey("notification_outbox.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("type", sa.String(48), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("link", sa.String(512), nullable=True),
        sa.Column("data", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint("outbox_id", "user_id", name="uq_notification_outbox_user"),
    )
    op.create_index("ix_notifications_user_created", "notifications", ["tenant_id", "user_id", "created_at"])

    op.create_table(
        "workflow_checkpoints",
        _tenant(),
        _exec(),
        sa.Column("checkpoint_ns", sa.String(255), nullable=False, server_default=""),
        sa.Column("checkpoint_id", sa.String(64), nullable=False),
        sa.Column("parent_checkpoint_id", sa.String(64), nullable=True),
        sa.Column("checkpoint_type", sa.String(32), nullable=False),
        sa.Column("checkpoint", sa.LargeBinary(), nullable=False),
        sa.Column("metadata_type", sa.String(32), nullable=False),
        sa.Column("metadata", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("execution_id", "checkpoint_ns", "checkpoint_id"),
    )
    op.create_index("ix_workflow_checkpoints_tenant_id", "workflow_checkpoints", ["tenant_id"])

    op.create_table(
        "workflow_checkpoint_blobs",
        _tenant(),
        _exec(),
        sa.Column("checkpoint_ns", sa.String(255), nullable=False, server_default=""),
        sa.Column("channel", sa.String(255), nullable=False),
        sa.Column("version", sa.String(128), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("execution_id", "checkpoint_ns", "channel", "version"),
    )
    op.create_index("ix_workflow_checkpoint_blobs_tenant_id", "workflow_checkpoint_blobs", ["tenant_id"])

    op.create_table(
        "workflow_checkpoint_writes",
        _tenant(),
        _exec(),
        sa.Column("checkpoint_ns", sa.String(255), nullable=False, server_default=""),
        sa.Column("checkpoint_id", sa.String(64), nullable=False),
        sa.Column("task_id", sa.String(128), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(255), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("task_path", sa.String(255), nullable=False, server_default=""),
        sa.PrimaryKeyConstraint("execution_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"),
    )
    op.create_index("ix_workflow_checkpoint_writes_tenant_id", "workflow_checkpoint_writes", ["tenant_id"])

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid) "
            "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true)::uuid)"
        )


def downgrade() -> None:
    # Enum values added to execution_status / node_execution_status cannot be
    # removed in PostgreSQL; they are left in place (harmless).
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
