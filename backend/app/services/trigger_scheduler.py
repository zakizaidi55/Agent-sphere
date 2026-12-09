"""Durable, multi-instance-safe schedule runner.

`run_scheduler_tick` can be invoked from any number of processes at any
time (ARQ cron in every worker, `python -m app.scheduler`, tests):

* A due trigger is claimed with ``SELECT ... FOR UPDATE SKIP LOCKED`` so
  concurrent instances never process the same row.
* Inside the same transaction the run is recorded in ``trigger_runs``
  (unique per trigger + scheduled slot), the execution row is created,
  and ``next_run_at`` is advanced — all or nothing.
* The queue enqueue happens after commit. If that (or the process) dies,
  the execution remains ``queued`` and `requeue_stranded_executions`
  re-enqueues it (ARQ job ids are deterministic, so this is idempotent).
* Misfire policy: after downtime a recurring schedule fires **once** for
  the most recent due slot (missed slots are coalesced); a slot overdue
  by more than ``SCHEDULER_MISFIRE_GRACE_SECONDS`` is skipped and
  recorded as ``skipped_misfire``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select

from app.core.config import get_settings
from app.core.database import AdminSessionLocal
from app.models.trigger import TriggerRunStatus, TriggerState, TriggerType, WorkflowTrigger
from app.models.workflow import ExecutionStatus, WorkflowExecution
from app.services.schedule_calc import ScheduleError, compute_next_run
from app.services.trigger_dispatch import (
    enqueue_trigger_execution,
    fire_trigger,
    set_tenant_context,
)

LOGGER = logging.getLogger("agentsphere.scheduler")


@dataclass
class TickResult:
    fired: int = 0
    skipped: int = 0
    failed: int = 0
    requeued: int = 0
    execution_ids: list[str] = field(default_factory=list)


def schedule_idempotency_key(trigger_id, slot: datetime) -> str:
    return f"sched:{trigger_id}:{slot.astimezone(UTC).isoformat()}"


def initial_next_run(trigger: WorkflowTrigger, now: datetime) -> datetime | None:
    anchor = trigger.created_at or now
    try:
        return compute_next_run(trigger.config, after=now, anchor=anchor)
    except ScheduleError:
        return None


async def _process_one(session, trigger: WorkflowTrigger, now: datetime, result: TickResult):
    settings = get_settings()
    slot = trigger.next_run_at
    assert slot is not None
    await set_tenant_context(session, trigger.tenant_id)

    overdue = (now - slot).total_seconds()
    key = schedule_idempotency_key(trigger.id, slot)
    execution = None
    if overdue > settings.scheduler_misfire_grace_seconds:
        fired = await fire_trigger(
            session,
            trigger,
            idempotency_key=key,
            input_data={},
            scheduled_for=slot,
            force_status=TriggerRunStatus.skipped_misfire,
            detail={"overdue_seconds": int(overdue)},
            now=now,
        )
        result.skipped += 1
    else:
        input_data = {
            "schedule": {
                "triggerId": str(trigger.id),
                "scheduledFor": slot.astimezone(UTC).isoformat(),
                "firedAt": now.isoformat(),
            },
            **(trigger.config.get("inputData") or {}),
        }
        fired = await fire_trigger(
            session,
            trigger,
            idempotency_key=key,
            input_data=input_data,
            scheduled_for=slot,
            context={"scheduled_for": slot.astimezone(UTC).isoformat()},
            now=now,
        )
        execution = fired.execution
        if fired.status == TriggerRunStatus.enqueued.value:
            result.fired += 1
        elif fired.status == TriggerRunStatus.failed.value:
            result.failed += 1
        else:
            result.skipped += 1

    # Coalesce: next occurrence strictly after *now* (not after the slot).
    try:
        nxt = compute_next_run(
            trigger.config, after=max(now, slot), anchor=trigger.created_at or now
        )
    except ScheduleError:
        nxt = None
    trigger.next_run_at = nxt
    if nxt is None and trigger.state == TriggerState.active.value:
        trigger.state = TriggerState.completed.value
    await session.commit()
    if execution is not None:
        await enqueue_trigger_execution(execution)
        result.execution_ids.append(str(execution.id))


async def requeue_stranded_executions(session_factory=None, now: datetime | None = None) -> int:
    """Re-enqueue trigger-created executions that were committed but never
    reached the queue (crash / Redis outage between commit and enqueue)."""
    settings = get_settings()
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(seconds=settings.scheduler_stranded_execution_seconds)
    factory = session_factory or AdminSessionLocal
    count = 0
    async with factory() as session:
        rows = (
            await session.execute(
                select(WorkflowExecution)
                .where(
                    WorkflowExecution.status == ExecutionStatus.queued,
                    WorkflowExecution.created_at < cutoff,
                    # trigger-created executions never picked up, or approval
                    # resumes whose enqueue was lost.
                    or_(
                        and_(
                            WorkflowExecution.metadata_json.has_key("trigger"),  # noqa: W601
                            WorkflowExecution.started_at.is_(None),
                        ),
                        WorkflowExecution.metadata_json.has_key("resume"),  # noqa: W601
                    ),
                )
                .limit(settings.scheduler_batch_size)
            )
        ).scalars().all()
    for execution in rows:
        if await enqueue_trigger_execution(execution):
            count += 1
    return count


async def run_scheduler_tick(
    *, now: datetime | None = None, session_factory=None
) -> TickResult:
    settings = get_settings()
    now = now or datetime.now(UTC)
    factory = session_factory or AdminSessionLocal
    result = TickResult()

    for _ in range(settings.scheduler_batch_size):
        async with factory() as session:
            trigger = (
                await session.execute(
                    select(WorkflowTrigger)
                    .where(
                        WorkflowTrigger.trigger_type == TriggerType.schedule.value,
                        WorkflowTrigger.state == TriggerState.active.value,
                        WorkflowTrigger.next_run_at.is_not(None),
                        WorkflowTrigger.next_run_at <= now,
                    )
                    .order_by(WorkflowTrigger.next_run_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if trigger is None:
                break
            try:
                await _process_one(session, trigger, now, result)
            except Exception:
                await session.rollback()
                LOGGER.exception("scheduler failed processing trigger %s", trigger.id)
                # Avoid a hot loop on a poisoned row: push it out one poll.
                async with factory() as fix:
                    row = (
                        await fix.execute(
                            select(WorkflowTrigger)
                            .where(WorkflowTrigger.id == trigger.id)
                            .with_for_update(skip_locked=True)
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        row.next_run_at = now + timedelta(
                            seconds=settings.scheduler_poll_interval_seconds
                        )
                        row.last_run_status = "scheduler_error"
                        await fix.commit()
                result.failed += 1

    try:
        # Wall clock, not the (possibly simulated) tick time: compared with
        # the DB-assigned created_at.
        result.requeued = await requeue_stranded_executions(factory)
    except Exception:
        LOGGER.exception("stranded execution sweep failed")
    return result
