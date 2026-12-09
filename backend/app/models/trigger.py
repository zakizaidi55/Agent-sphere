"""Trigger & automation persistence (Milestone 10).

`WorkflowTrigger` is the single runtime representation of anything that
can start a workflow other than a human pressing "Run": schedules,
webhooks and internal-event subscriptions. `TriggerRun` is the durable,
idempotent ledger of every firing; `WebhookDelivery` is the debug log of
inbound webhook requests.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TriggerType(str, enum.Enum):
    schedule = "schedule"
    webhook = "webhook"
    event = "event"


class TriggerState(str, enum.Enum):
    active = "active"
    paused = "paused"
    disabled = "disabled"
    # One-time schedule that has fired, or a recurring schedule whose
    # end date has passed.
    completed = "completed"


class TriggerRunStatus(str, enum.Enum):
    enqueued = "enqueued"
    skipped_misfire = "skipped_misfire"
    skipped_limit = "skipped_limit"
    skipped_loop = "skipped_loop"
    failed = "failed"


class WebhookOutcome(str, enum.Enum):
    accepted = "accepted"
    duplicate = "duplicate"
    auth_failed = "auth_failed"
    replay = "replay"
    invalid_payload = "invalid_payload"
    method_not_allowed = "method_not_allowed"
    payload_too_large = "payload_too_large"
    workflow_unavailable = "workflow_unavailable"
    enqueue_failed = "enqueue_failed"
    execution_limit = "execution_limit"


class WorkflowTrigger(Base):
    __tablename__ = "workflow_triggers"
    __table_args__ = (
        Index("ix_workflow_triggers_tenant_id", "tenant_id"),
        Index("ix_workflow_triggers_workflow_id", "workflow_id"),
        Index(
            "ix_workflow_triggers_due",
            "next_run_at",
            postgresql_where=text("trigger_type = 'schedule' AND state = 'active'"),
        ),
        Index(
            "uq_workflow_triggers_node",
            "workflow_id",
            "node_id",
            unique=True,
            postgresql_where=text("node_id IS NOT NULL"),
        ),
        Index("uq_workflow_triggers_public_id", "public_id", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False
    )
    # Set when this trigger was synced from a trigger node in a published
    # workflow definition; NULL for triggers created directly via the API.
    node_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    trigger_type: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default=TriggerState.active.value
    )
    disabled_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    # --- schedule bookkeeping ---
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_run_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    run_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )

    # --- webhook bookkeeping ---
    public_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous_secret_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    secret_rotated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class TriggerRun(Base):
    """One firing (or deliberately skipped firing) of a trigger. The
    unique (trigger_id, idempotency_key) constraint is what makes
    scheduled/event firing exactly-once across scheduler instances."""

    __tablename__ = "trigger_runs"
    __table_args__ = (
        UniqueConstraint("trigger_id", "idempotency_key", name="uq_trigger_run_key"),
        Index("ix_trigger_runs_tenant_id", "tenant_id"),
        Index("ix_trigger_runs_trigger_id_created", "trigger_id", "created_at"),
        Index("ix_trigger_runs_execution_id", "execution_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    trigger_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workflow_triggers.id", ondelete="CASCADE"),
        nullable=False,
    )
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    scheduled_for: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        Index("ix_webhook_deliveries_tenant_id", "tenant_id"),
        Index("ix_webhook_deliveries_trigger_received", "trigger_id", "received_at"),
        Index(
            "uq_webhook_deliveries_idempotency",
            "trigger_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL AND outcome = 'accepted'"),
        ),
        Index(
            "uq_webhook_deliveries_signature",
            "trigger_id",
            "signature_hash",
            unique=True,
            postgresql_where=text("signature_hash IS NOT NULL AND outcome = 'accepted'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    trigger_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workflow_triggers.id", ondelete="CASCADE"),
        nullable=False,
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    signature_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    headers: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    body_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Only stored for authenticated requests; truncated.
    payload_preview: Mapped[str | None] = mapped_column(Text, nullable=True)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
