"""Workspace plans, subscriptions, usage metering and quota reservations

Revision ID: e7a8b9c0d1e2
Revises: d6f7a8b9c0d1
Create Date: 2026-12-10 09:00:00.000000
"""

import json
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.billing.plans import DEFAULT_PLANS

revision = "e7a8b9c0d1e2"
down_revision = "d6f7a8b9c0d1"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())
TENANT_TABLES = ["workspace_subscriptions", "usage_events", "usage_rollups", "quota_reservations", "usage_warnings"]


def _tenant(pk=False):
    return sa.Column("tenant_id", UUID, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, primary_key=pk)


def _ts(name, nullable=False, default=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=sa.func.now() if default else None)


def upgrade() -> None:
    op.execute("ALTER TYPE invitation_status ADD VALUE IF NOT EXISTS 'declined'")
    op.create_table(
        "plans",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("key", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("limits", JSONB, nullable=False, server_default="{}"),
        sa.Column("features", JSONB, nullable=False, server_default="{}"),
        sa.Column("warning_thresholds", JSONB, nullable=False, server_default="[80, 90]"),
        _ts("created_at"), _ts("updated_at"),
    )
    op.create_table(
        "workspace_subscriptions",
        sa.Column("id", UUID, primary_key=True), _tenant(),
        sa.Column("plan_id", UUID, sa.ForeignKey("plans.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
        _ts("effective_at"), _ts("ends_at", True, False),
        sa.Column("limit_overrides", JSONB, nullable=False, server_default="{}"),
        sa.Column("changed_by", UUID, nullable=True),
        sa.Column("change_reason", sa.String(255), nullable=True),
        sa.Column("billing_provider", sa.String(32), nullable=True),
        sa.Column("provider_customer_id", sa.String(128), nullable=True),
        sa.Column("provider_subscription_id", sa.String(128), nullable=True),
        _ts("created_at"),
    )
    op.create_index("uq_workspace_subscription_current", "workspace_subscriptions", ["tenant_id"],
                    unique=True, postgresql_where=sa.text("is_current"))
    op.create_table(
        "usage_events",
        sa.Column("id", UUID, primary_key=True), _tenant(),
        sa.Column("resource_type", sa.String(48), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 4), nullable=False),
        sa.Column("unit", sa.String(16), nullable=False, server_default="count"),
        sa.Column("source", sa.String(16), nullable=False, server_default="measured"),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        _ts("occurred_at"),
        sa.Column("resource_id", sa.String(128), nullable=True),
        sa.Column("execution_id", UUID, nullable=True),
        sa.Column("user_id", UUID, nullable=True),
        sa.Column("metadata", JSONB, nullable=False, server_default="{}"),
        sa.Column("cost_usd", sa.Numeric(14, 6), nullable=True),
        sa.Column("cost_source", sa.String(16), nullable=True),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_usage_event_key"),
    )
    op.create_index("ix_usage_events_tenant_type_time", "usage_events", ["tenant_id", "resource_type", "occurred_at"])
    op.create_table(
        "usage_rollups",
        _tenant(True),
        sa.Column("period", sa.String(8), primary_key=True),
        sa.Column("period_start", sa.Date(), primary_key=True),
        sa.Column("resource_type", sa.String(48), primary_key=True),
        sa.Column("source", sa.String(16), primary_key=True),
        sa.Column("quantity", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("event_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(14, 6), nullable=False, server_default="0"),
    )
    op.create_table(
        "quota_reservations",
        sa.Column("id", UUID, primary_key=True), _tenant(),
        sa.Column("resource_type", sa.String(48), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 4), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False, server_default="monthly"),
        sa.Column("status", sa.String(12), nullable=False, server_default="reserved"),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("resource_id", sa.String(128), nullable=True),
        _ts("expires_at", False, False), _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_quota_reservation_key"),
    )
    op.create_index("ix_quota_reservations_active", "quota_reservations", ["tenant_id", "resource_type", "status"])
    op.create_table(
        "usage_warnings",
        sa.Column("id", UUID, primary_key=True), _tenant(),
        sa.Column("resource_type", sa.String(48), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("threshold", sa.Integer(), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("tenant_id", "resource_type", "period_start", "threshold", name="uq_usage_warning"),
    )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid) "
            "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true)::uuid)"
        )
    # `plans` is global reference data: readable by everyone, writable only by the admin role.
    op.execute("REVOKE INSERT, UPDATE, DELETE ON plans FROM agentsphere_app")
    # Audit rows are append-only for the application role.
    op.execute("REVOKE UPDATE, DELETE ON audit_logs FROM agentsphere_app")

    # Seed default plans and grandfather existing workspaces onto Enterprise so nothing
    # that already exists is suddenly over a limit. New workspaces start on the default plan.
    bind = op.get_bind()
    ids = {}
    for p in DEFAULT_PLANS:
        pid = uuid.uuid4()
        ids[p["key"]] = pid
        bind.execute(sa.text(
            "INSERT INTO plans (id, key, name, description, sort_order, is_public, limits, features, warning_thresholds) "
            "VALUES (:id, :key, :name, :d, :o, true, CAST(:l AS jsonb), CAST(:f AS jsonb), CAST(:w AS jsonb))"
        ), {"id": pid, "key": p["key"], "name": p["name"], "d": p["description"], "o": p["sort_order"],
            "l": json.dumps(p["limits"]), "f": json.dumps(p["features"]), "w": json.dumps([80, 90])})
    bind.execute(sa.text(
        "INSERT INTO workspace_subscriptions (id, tenant_id, plan_id, status, is_current, change_reason) "
        "SELECT gen_random_uuid(), t.id, :pid, 'active', true, 'migrated: existing workspace grandfathered' FROM tenants t"
    ), {"pid": ids["enterprise"]})


def downgrade() -> None:
    op.execute("GRANT INSERT, UPDATE, DELETE ON plans TO agentsphere_app")
    op.execute("GRANT UPDATE, DELETE ON audit_logs TO agentsphere_app")
    for table in reversed(TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
    op.drop_table("plans")
