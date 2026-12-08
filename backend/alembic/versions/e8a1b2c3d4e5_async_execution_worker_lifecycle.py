"""Async execution worker lifecycle fields and statuses

Revision ID: e8a1b2c3d4e5
Revises: c2b7f4e9a1d0
Create Date: 2026-12-08 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "e8a1b2c3d4e5"
down_revision = "c2b7f4e9a1d0"
branch_labels = None
depends_on = None


EXECUTION_STATUS_OLD = postgresql.ENUM(
    "pending", "running", "completed", "failed", "cancelled", name="execution_status_old"
)
EXECUTION_STATUS_NEW = postgresql.ENUM(
    "queued", "running", "completed", "failed", "cancelled", "retrying", name="execution_status"
)


def upgrade() -> None:
    # Transition enum value `pending` -> `queued`, then add `retrying`.
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (
            SELECT 1 FROM pg_type t
            JOIN pg_enum e ON e.enumtypid = t.oid
            WHERE t.typname = 'execution_status' AND e.enumlabel = 'pending'
          ) AND NOT EXISTS (
            SELECT 1 FROM pg_type t
            JOIN pg_enum e ON e.enumtypid = t.oid
            WHERE t.typname = 'execution_status' AND e.enumlabel = 'queued'
          ) THEN
            ALTER TYPE execution_status RENAME VALUE 'pending' TO 'queued';
          END IF;
        END
        $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_type t
            JOIN pg_enum e ON e.enumtypid = t.oid
            WHERE t.typname = 'execution_status' AND e.enumlabel = 'retrying'
          ) THEN
            ALTER TYPE execution_status ADD VALUE 'retrying';
          END IF;
        END
        $$;
        """
    )

    op.add_column(
        "workflow_executions",
        sa.Column("queue_job_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("timeout_seconds", sa.Integer(), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column("worker_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "workflow_executions",
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )

    op.create_index(
        "ix_workflow_executions_queue_job_id",
        "workflow_executions",
        ["queue_job_id"],
        unique=False,
    )

    op.execute("UPDATE workflow_executions SET status = 'queued' WHERE status::text = 'pending'")
    op.execute("ALTER TABLE workflow_executions ALTER COLUMN status SET DEFAULT 'queued'")


def downgrade() -> None:
    op.drop_index("ix_workflow_executions_queue_job_id", table_name="workflow_executions")

    op.drop_column("workflow_executions", "metadata_json")
    op.drop_column("workflow_executions", "worker_id")
    op.drop_column("workflow_executions", "dead_lettered_at")
    op.drop_column("workflow_executions", "next_retry_at")
    op.drop_column("workflow_executions", "cancelled_at")
    op.drop_column("workflow_executions", "cancel_requested_at")
    op.drop_column("workflow_executions", "last_heartbeat_at")
    op.drop_column("workflow_executions", "timeout_seconds")
    op.drop_column("workflow_executions", "max_retries")
    op.drop_column("workflow_executions", "retry_count")
    op.drop_column("workflow_executions", "idempotency_key")
    op.drop_column("workflow_executions", "queue_job_id")

    # Rebuild enum because PostgreSQL does not support removing enum values.
    EXECUTION_STATUS_OLD.create(op.get_bind(), checkfirst=True)
    op.execute("UPDATE workflow_executions SET status = 'failed' WHERE status::text = 'retrying'")
    op.execute("UPDATE workflow_executions SET status = 'pending' WHERE status::text = 'queued'")
    op.execute(
        """
        ALTER TABLE workflow_executions
        ALTER COLUMN status TYPE execution_status_old
        USING status::text::execution_status_old
        """
    )
    op.execute("DROP TYPE execution_status")
    op.execute("ALTER TYPE execution_status_old RENAME TO execution_status")
    op.execute("ALTER TABLE workflow_executions ALTER COLUMN status SET DEFAULT 'pending'")
