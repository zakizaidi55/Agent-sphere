"""Shared trigger firing path.

Every automated start of a workflow (schedule, webhook, event) goes
through `fire_trigger`, which:

1. claims an idempotency key in `trigger_runs` (unique per trigger) so a
   duplicate firing — from a second scheduler instance, a redelivered
   webhook or a replayed event — is a no-op,
2. enforces the per-workflow active-execution limit,
3. creates the execution via the *existing* `create_queued_execution`
   (publication check, definition validation, input-size limit), and
4. leaves the job enqueue to `enqueue_trigger_execution`, called *after*
   the caller commits, using the existing ARQ queue.

If the process dies between commit and enqueue the execution stays
`queued`; the scheduler's stranded-execution sweep (and the worker's
startup recovery) re-enqueue it with the same deterministic job id.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.billing.errors import QuotaError
from app.engine.executor import ExecutionError, create_queued_execution
from app.models.trigger import (
    TriggerRun,
    TriggerRunStatus,
    TriggerState,
    TriggerType,
    WorkflowTrigger,
)
from app.models.workflow import ExecutionStatus, WorkflowExecution
from app.services.execution_events_bus import publish_execution_event
from app.services.execution_monitoring import (
    build_execution_event_payload,
    record_execution_event,
)
from app.workers.queue import enqueue_workflow_execution_job

LOGGER = logging.getLogger("agentsphere.triggers")
ACTIVE_STATUSES = (
    ExecutionStatus.queued,
    ExecutionStatus.running,
    ExecutionStatus.retrying,
)


async def set_tenant_context(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """(Re)applies the RLS tenant context. Transaction-local, so it must be
    re-applied after every commit."""
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :t, true)"),
        {"t": str(tenant_id)},
    )


def execution_idempotency_key(trigger_id: uuid.UUID, key: str) -> str:
    digest = hashlib.sha256(key.encode()).hexdigest()[:24]
    return f"trg:{trigger_id}:{digest}"


@dataclass
class FireResult:
    created: bool  # False => duplicate idempotency key (nothing new happened)
    run: TriggerRun
    execution: WorkflowExecution | None = None

    @property
    def status(self) -> str:
        return self.run.status


async def _active_execution_count(db: AsyncSession, tenant_id, workflow_id) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(WorkflowExecution)
        .where(
            WorkflowExecution.tenant_id == tenant_id,
            WorkflowExecution.workflow_id == workflow_id,
            WorkflowExecution.status.in_(ACTIVE_STATUSES),
        )
    )
    return int(result.scalar_one())


def _apply_run_to_trigger(trigger: WorkflowTrigger, run: TriggerRun, now: datetime) -> None:
    settings = get_settings()
    trigger.last_run_at = now
    trigger.last_run_status = run.status
    trigger.last_execution_id = run.execution_id
    if run.status == TriggerRunStatus.enqueued.value:
        trigger.run_count += 1
        trigger.consecutive_failures = 0
    elif run.status == TriggerRunStatus.failed.value:
        trigger.consecutive_failures += 1
        # Only schedules auto-pause: they would otherwise fail forever and
        # unattended. Webhooks/events are driven by external callers.
        if (
            trigger.trigger_type == TriggerType.schedule.value
            and trigger.consecutive_failures >= settings.scheduler_auto_pause_after_failures
            and trigger.state == TriggerState.active.value
        ):
            trigger.state = TriggerState.paused.value
            trigger.disabled_reason = "auto_paused_failures"


async def fire_trigger(
    db: AsyncSession,
    trigger: WorkflowTrigger,
    *,
    idempotency_key: str,
    input_data: dict[str, Any],
    scheduled_for: datetime | None = None,
    context: dict[str, Any] | None = None,
    force_status: TriggerRunStatus | None = None,
    detail: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> FireResult:
    """Caller owns the transaction (and the tenant context). Does not
    commit and does not enqueue."""
    settings = get_settings()
    now = now or datetime.now(UTC)
    run_id = uuid.uuid4()

    inserted = await db.execute(
        pg_insert(TriggerRun)
        .values(
            id=run_id,
            tenant_id=trigger.tenant_id,
            trigger_id=trigger.id,
            workflow_id=trigger.workflow_id,
            idempotency_key=idempotency_key,
            scheduled_for=scheduled_for,
            status=(force_status or TriggerRunStatus.enqueued).value,
            detail=detail or {},
        )
        .on_conflict_do_nothing(constraint="uq_trigger_run_key")
        .returning(TriggerRun.id)
    )
    if inserted.scalar_one_or_none() is None:
        existing = (
            await db.execute(
                select(TriggerRun).where(
                    TriggerRun.trigger_id == trigger.id,
                    TriggerRun.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one()
        return FireResult(created=False, run=existing)

    run = (await db.execute(select(TriggerRun).where(TriggerRun.id == run_id))).scalar_one()

    if force_status is not None:
        _apply_run_to_trigger(trigger, run, now)
        await db.flush()
        return FireResult(created=True, run=run)

    if (
        await _active_execution_count(db, trigger.tenant_id, trigger.workflow_id)
        >= settings.trigger_max_active_executions_per_workflow
    ):
        run.status = TriggerRunStatus.skipped_limit.value
        run.error = "Workflow has too many active executions"
        _apply_run_to_trigger(trigger, run, now)
        await db.flush()
        return FireResult(created=True, run=run)

    try:
        execution = await create_queued_execution(
            db,
            tenant_id=trigger.tenant_id,
            user_id=trigger.created_by,
            workflow_id=trigger.workflow_id,
            input_data=input_data,
            max_input_bytes=settings.workflow_execution_max_input_bytes,
            max_retries=settings.workflow_retry_max_attempts,
            timeout_seconds=settings.workflow_execution_timeout_seconds,
            idempotency_key=execution_idempotency_key(trigger.id, idempotency_key),
            metadata={
                "trigger": {
                    "trigger_id": str(trigger.id),
                    "type": trigger.trigger_type,
                    "run_id": str(run.id),
                    **(context or {}),
                }
            },
            commit=False,
        )
    except (ExecutionError, QuotaError) as exc:
        run.status = TriggerRunStatus.failed.value
        run.error = (exc.message if isinstance(exc, QuotaError) else str(exc))[:1000]
        _apply_run_to_trigger(trigger, run, now)
        await db.flush()
        return FireResult(created=True, run=run)

    run.execution_id = execution.id
    event = await record_execution_event(
        db,
        tenant_id=trigger.tenant_id,
        execution_id=execution.id,
        workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id,
        event_type="execution_queued",
        status=execution.status.value,
        retry_count=execution.retry_count,
        queue_job_id=execution.queue_job_id,
        message=f"Execution queued by {trigger.trigger_type} trigger",
    )
    _apply_run_to_trigger(trigger, run, now)
    await db.flush()
    try:
        await publish_execution_event(
            str(trigger.tenant_id), build_execution_event_payload(event)
        )
    except Exception:  # noqa: BLE001 - realtime fanout is best effort
        pass
    return FireResult(created=True, run=run, execution=execution)


async def enqueue_trigger_execution(execution: WorkflowExecution) -> bool:
    """Enqueue on the existing ARQ queue. Never raises: on failure the
    execution stays `queued` and is picked up by the stranded sweep."""
    try:
        await enqueue_workflow_execution_job(
            str(execution.id),
            tenant_id=str(execution.tenant_id),
            job_id=execution.queue_job_id or f"wfexec:{execution.id}",
        )
        return True
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning(
            "trigger enqueue failed for execution %s (%s); will be re-enqueued",
            execution.id,
            type(exc).__name__,
        )
        return False
