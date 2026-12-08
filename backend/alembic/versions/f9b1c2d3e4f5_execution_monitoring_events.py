"""Execution monitoring events and node duration fields

Revision ID: f9b1c2d3e4f5
Revises: e8a1b2c3d4e5
Create Date: 2026-12-08 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "f9b1c2d3e4f5"
down_revision = "e8a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("node_executions", sa.Column("duration_ms", sa.Integer(), nullable=True))

    op.create_table(
        "execution_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("execution_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workflow_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workflow_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=True),
        sa.Column("node_id", sa.String(length=128), nullable=True),
        sa.Column("node_type", sa.String(length=64), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("queue_job_id", sa.String(length=128), nullable=True),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["execution_id"], ["workflow_executions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workflow_version_id"], ["workflow_versions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index("ix_execution_events_tenant_id", "execution_events", ["tenant_id"], unique=False)
    op.create_index("ix_execution_events_execution_id", "execution_events", ["execution_id"], unique=False)
    op.create_index("ix_execution_events_workflow_id", "execution_events", ["workflow_id"], unique=False)
    op.create_index("ix_execution_events_created_at", "execution_events", ["created_at"], unique=False)

    op.execute("ALTER TABLE execution_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE execution_events FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON execution_events
            USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid)
            WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true)::uuid)
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON execution_events")
    op.drop_index("ix_execution_events_created_at", table_name="execution_events")
    op.drop_index("ix_execution_events_workflow_id", table_name="execution_events")
    op.drop_index("ix_execution_events_execution_id", table_name="execution_events")
    op.drop_index("ix_execution_events_tenant_id", table_name="execution_events")
    op.drop_table("execution_events")

    op.drop_column("node_executions", "duration_ms")
