"""Trigger lifecycle: create / update / state changes / secret rotation /
publish-time sync from workflow trigger nodes. All functions assume the
caller has already authorised the action and set the tenant context; they
flush but do not commit."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.config import get_settings
from app.models.trigger import TriggerState, TriggerType, WorkflowTrigger
from app.schemas.trigger import TriggerRead, TriggerWithSecret, WebhookInfo
from app.schemas.workflow import WorkflowDefinition
from app.services.schedule_calc import ScheduleError, compute_next_run
from app.services.trigger_config import (
    TriggerConfigError,
    validate_config,
)
from app.services.trigger_scheduler import initial_next_run
from app.services.webhook_security import (
    encrypt_secret,
    generate_public_id,
    generate_secret,
)

TRIGGER_NODE_TYPES = {"schedule_trigger": "schedule", "webhook_trigger": "webhook"}
WEBHOOK_PATH_PREFIX = "/api/v1/hooks/"


class TriggerServiceError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def to_read(trigger: WorkflowTrigger, workflow_name: str | None = None) -> TriggerRead:
    webhook = None
    if trigger.trigger_type == TriggerType.webhook.value and trigger.public_id:
        previous_valid = (
            trigger.previous_secret_expires_at
            if trigger.previous_secret_encrypted
            and trigger.previous_secret_expires_at
            and trigger.previous_secret_expires_at > datetime.now(UTC)
            else None
        )
        webhook = WebhookInfo(
            publicId=trigger.public_id,
            path=f"{WEBHOOK_PATH_PREFIX}{trigger.public_id}",
            hasSecret=bool(trigger.secret_encrypted),
            secretRotatedAt=trigger.secret_rotated_at,
            previousSecretValidUntil=previous_valid,
        )
    return TriggerRead(
        id=trigger.id,
        workflowId=trigger.workflow_id,
        workflowName=workflow_name,
        nodeId=trigger.node_id,
        source="node" if trigger.node_id else "api",
        type=trigger.trigger_type,
        name=trigger.name,
        state=trigger.state,
        disabledReason=trigger.disabled_reason,
        config=trigger.config,
        nextRunAt=trigger.next_run_at,
        lastRunAt=trigger.last_run_at,
        lastRunStatus=trigger.last_run_status,
        lastExecutionId=trigger.last_execution_id,
        runCount=trigger.run_count,
        consecutiveFailures=trigger.consecutive_failures,
        webhook=webhook,
        createdAt=trigger.created_at,
        updatedAt=trigger.updated_at,
    )


def to_read_with_secret(
    trigger: WorkflowTrigger, secret: str | None, workflow_name: str | None = None
) -> TriggerWithSecret:
    return TriggerWithSecret(**to_read(trigger, workflow_name).model_dump(), secret=secret)


async def _count_triggers(db: AsyncSession, tenant_id, workflow_id) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(WorkflowTrigger)
                .where(
                    WorkflowTrigger.tenant_id == tenant_id,
                    WorkflowTrigger.workflow_id == workflow_id,
                )
            )
        ).scalar_one()
    )


def _validate(trigger_type: str, config: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    try:
        return validate_config(
            trigger_type,
            config,
            **({"require_future": creating} if trigger_type == "schedule" else {}),
        )
    except TriggerConfigError as exc:
        raise TriggerServiceError(str(exc), 422) from exc


def _init_webhook(trigger: WorkflowTrigger) -> str:
    secret = generate_secret()
    trigger.public_id = generate_public_id()
    trigger.secret_encrypted = encrypt_secret(secret)
    trigger.secret_rotated_at = datetime.now(UTC)
    return secret


def _schedule_or_fail(trigger: WorkflowTrigger, now: datetime) -> None:
    trigger.next_run_at = initial_next_run(trigger, now)


async def create_trigger(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    workflow_id: uuid.UUID,
    trigger_type: str,
    name: str,
    config: dict[str, Any],
    node_id: str | None = None,
    audit: bool = True,
) -> tuple[WorkflowTrigger, str | None]:
    settings = get_settings()
    if node_id is None and await _count_triggers(db, tenant_id, workflow_id) >= settings.trigger_max_per_workflow:
        raise TriggerServiceError("Too many triggers for this workflow", 409)
    normalised = _validate(trigger_type, config, creating=node_id is None)
    now = datetime.now(UTC)
    trigger = WorkflowTrigger(
        tenant_id=tenant_id,
        workflow_id=workflow_id,
        node_id=node_id,
        trigger_type=trigger_type,
        name=name,
        config=normalised,
        created_by=user_id,
        state=(
            TriggerState.disabled.value
            if normalised.get("enabled") is False
            else TriggerState.active.value
        ),
        created_at=now,
        updated_at=now,
    )
    secret = None
    if trigger_type == "webhook":
        secret = _init_webhook(trigger)
    if trigger_type == "schedule":
        _schedule_or_fail(trigger, now)
        if trigger.next_run_at is None:
            trigger.state = TriggerState.completed.value
    db.add(trigger)
    await db.flush()
    if audit:
        await record_audit_event(
            db,
            action="trigger.created",
            resource_type="workflow_trigger",
            resource_id=str(trigger.id),
            tenant_id=tenant_id,
            user_id=user_id,
            metadata={"type": trigger_type, "workflow_id": str(workflow_id), "name": name},
        )
    return trigger, secret


async def update_trigger(
    db: AsyncSession,
    trigger: WorkflowTrigger,
    *,
    user_id: uuid.UUID,
    name: str | None,
    config: dict[str, Any] | None,
) -> WorkflowTrigger:
    if trigger.node_id:
        raise TriggerServiceError(
            "This trigger is defined by a workflow trigger node. Edit the node in the "
            "workflow builder and republish, or use enable/disable/pause/resume.",
            409,
        )
    changed: list[str] = []
    if name is not None and name != trigger.name:
        trigger.name = name
        changed.append("name")
    if config is not None:
        normalised = _validate(trigger.trigger_type, config, creating=False)
        if normalised != trigger.config:
            trigger.config = normalised
            changed.append("config")
            if trigger.trigger_type == "schedule":
                now = datetime.now(UTC)
                trigger.next_run_at = initial_next_run(trigger, now)
                if trigger.state in (TriggerState.active.value, TriggerState.completed.value):
                    trigger.state = (
                        TriggerState.active.value
                        if trigger.next_run_at
                        else TriggerState.completed.value
                    )
    await db.flush()
    await db.refresh(trigger)  # server-side updated_at
    await record_audit_event(
        db,
        action="trigger.updated",
        resource_type="workflow_trigger",
        resource_id=str(trigger.id),
        tenant_id=trigger.tenant_id,
        user_id=user_id,
        metadata={"changed": changed},
    )
    return trigger


_ACTIONS = {
    "enable": ({"disabled", "paused", "completed"}, TriggerState.active),
    "resume": ({"paused"}, TriggerState.active),
    "pause": ({"active"}, TriggerState.paused),
    "disable": ({"active", "paused", "completed"}, TriggerState.disabled),
}


async def change_state(
    db: AsyncSession, trigger: WorkflowTrigger, action: str, *, user_id: uuid.UUID
) -> WorkflowTrigger:
    allowed_from, target = _ACTIONS[action]
    if trigger.state not in allowed_from:
        raise TriggerServiceError(
            f"Cannot {action} a trigger that is {trigger.state}", 409
        )
    if target == TriggerState.active:
        if trigger.trigger_type == "schedule":
            now = datetime.now(UTC)
            nxt = initial_next_run(trigger, now)
            if nxt is None:
                raise TriggerServiceError("Schedule has no future runs (check runAt / endDate)", 409)
            trigger.next_run_at = nxt  # skip anything missed while inactive
        trigger.consecutive_failures = 0
        trigger.disabled_reason = None
    else:
        trigger.disabled_reason = "user" if target == TriggerState.disabled else trigger.disabled_reason
    trigger.state = target.value
    await db.flush()
    await db.refresh(trigger)
    await record_audit_event(
        db,
        action=f"trigger.{action}d" if action.endswith("e") else f"trigger.{action}ed",
        resource_type="workflow_trigger",
        resource_id=str(trigger.id),
        tenant_id=trigger.tenant_id,
        user_id=user_id,
        metadata={"state": trigger.state},
    )
    return trigger


async def rotate_secret(
    db: AsyncSession,
    trigger: WorkflowTrigger,
    *,
    user_id: uuid.UUID,
    grace_seconds: int | None,
) -> str:
    if trigger.trigger_type != TriggerType.webhook.value:
        raise TriggerServiceError("Only webhook triggers have secrets", 409)
    grace = (
        get_settings().webhook_secret_rotation_grace_seconds
        if grace_seconds is None
        else grace_seconds
    )
    now = datetime.now(UTC)
    if grace > 0 and trigger.secret_encrypted:
        trigger.previous_secret_encrypted = trigger.secret_encrypted
        trigger.previous_secret_expires_at = now + timedelta(seconds=grace)
    else:
        trigger.previous_secret_encrypted = None
        trigger.previous_secret_expires_at = None
    secret = generate_secret()
    trigger.secret_encrypted = encrypt_secret(secret)
    trigger.secret_rotated_at = now
    await db.flush()
    await db.refresh(trigger)
    await record_audit_event(
        db,
        action="trigger.secret_rotated",
        resource_type="workflow_trigger",
        resource_id=str(trigger.id),
        tenant_id=trigger.tenant_id,
        user_id=user_id,
        metadata={"grace_seconds": grace},
    )
    return secret


async def delete_trigger(db: AsyncSession, trigger: WorkflowTrigger, *, user_id: uuid.UUID) -> None:
    if trigger.node_id:
        raise TriggerServiceError(
            "This trigger is defined by a workflow trigger node. Remove the node and "
            "republish, or disable the trigger.",
            409,
        )
    await record_audit_event(
        db,
        action="trigger.deleted",
        resource_type="workflow_trigger",
        resource_id=str(trigger.id),
        tenant_id=trigger.tenant_id,
        user_id=user_id,
        metadata={"type": trigger.trigger_type, "workflow_id": str(trigger.workflow_id)},
    )
    await db.delete(trigger)
    await db.flush()


async def sync_workflow_triggers(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    workflow_id: uuid.UUID,
    definition: WorkflowDefinition,
) -> None:
    """Reconciles `workflow_triggers` with the trigger nodes of a freshly
    published definition. Config is assumed valid (publish validation ran
    first). Operator state (pause/disable) survives republishing unless
    the node's own `enabled` flag changed."""
    existing = {
        t.node_id: t
        for t in (
            await db.execute(
                select(WorkflowTrigger).where(
                    WorkflowTrigger.tenant_id == tenant_id,
                    WorkflowTrigger.workflow_id == workflow_id,
                    WorkflowTrigger.node_id.is_not(None),
                )
            )
        ).scalars()
    }
    seen: set[str] = set()
    now = datetime.now(UTC)
    for node in definition.nodes:
        trigger_type = TRIGGER_NODE_TYPES.get(node.type)
        if trigger_type is None:
            continue
        seen.add(node.id)
        config = validate_config(trigger_type, node.config or {})
        trigger = existing.get(node.id)
        if trigger is None:
            await create_trigger(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                workflow_id=workflow_id,
                trigger_type=trigger_type,
                name=node.name,
                config=config,
                node_id=node.id,
            )
            continue
        old_enabled = trigger.config.get("enabled", True)
        config_changed = config != trigger.config
        trigger.name = node.name
        trigger.config = config
        new_enabled = config.get("enabled", True)
        if trigger.disabled_reason == "node_removed":
            trigger.state = TriggerState.active.value if new_enabled else TriggerState.disabled.value
            trigger.disabled_reason = None
            config_changed = True
        elif new_enabled != old_enabled:
            trigger.state = TriggerState.active.value if new_enabled else TriggerState.disabled.value
            trigger.disabled_reason = None if new_enabled else "node_config"
            config_changed = True
        if trigger_type == "schedule" and config_changed:
            trigger.next_run_at = initial_next_run(trigger, now)
            if trigger.state == TriggerState.active.value and trigger.next_run_at is None:
                trigger.state = TriggerState.completed.value
        await record_audit_event(
            db,
            action="trigger.synced",
            resource_type="workflow_trigger",
            resource_id=str(trigger.id),
            tenant_id=tenant_id,
            user_id=user_id,
            metadata={"node_id": node.id, "config_changed": config_changed},
        )
    for node_id, trigger in existing.items():
        if node_id not in seen and trigger.state != TriggerState.disabled.value:
            trigger.state = TriggerState.disabled.value
            trigger.disabled_reason = "node_removed"
            await record_audit_event(
                db,
                action="trigger.disabled",
                resource_type="workflow_trigger",
                resource_id=str(trigger.id),
                tenant_id=tenant_id,
                user_id=user_id,
                metadata={"reason": "node_removed"},
            )
    await db.flush()
