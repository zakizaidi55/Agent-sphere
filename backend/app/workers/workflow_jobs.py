from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from arq.worker import Retry
from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.database import AdminSessionLocal, AsyncSessionLocal
from app.engine.executor import ExecutionError, run_execution_attempt
from app.models.workflow import ExecutionStatus, NodeExecution, NodeExecutionStatus, WorkflowExecution
from app.services.execution_events_bus import publish_execution_event
from app.services.execution_monitoring import (
    build_execution_event_payload,
    record_execution_event,
)

NON_IDEMPOTENT_NODE_TYPES = {"api_request", "webhook_trigger", "human_approval"}


def _calculate_backoff_seconds(attempt: int) -> int:
    settings = get_settings()
    base = max(settings.workflow_retry_backoff_seconds, 1)
    capped = min(base * (2 ** max(attempt - 1, 0)), settings.workflow_retry_backoff_max_seconds)
    return capped


async def _set_tenant_context(session, tenant_id: uuid.UUID, user_id: uuid.UUID | None) -> None:
    await session.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(tenant_id)},
    )
    if user_id:
        await session.execute(
            text("SELECT set_config('app.current_user_id', :user_id, true)"),
            {"user_id": str(user_id)},
        )


async def _get_execution(
    session, execution_id: uuid.UUID, tenant_id: uuid.UUID
) -> WorkflowExecution | None:
    result = await session.execute(
        select(WorkflowExecution).where(
            WorkflowExecution.id == execution_id,
            WorkflowExecution.tenant_id == tenant_id,
        )
    )
    return result.scalar_one_or_none()


async def _has_completed_non_idempotent_nodes(session, execution_id: uuid.UUID) -> bool:
    result = await session.execute(
        select(NodeExecution.id)
        .where(
            NodeExecution.execution_id == execution_id,
            NodeExecution.status == NodeExecutionStatus.completed,
            NodeExecution.node_type.in_(NON_IDEMPOTENT_NODE_TYPES),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _mark_dead_letter(session, execution: WorkflowExecution, reason: str) -> None:
    execution.dead_lettered_at = datetime.now(UTC)
    execution.metadata_json = {
        **(execution.metadata_json or {}),
        "dead_letter_reason": reason,
    }
    await session.flush()


async def _record_and_publish(
    session,
    execution: WorkflowExecution,
    *,
    event_type: str,
    status_value: str | None = None,
    message: str | None = None,
    payload: dict[str, Any] | None = None,
    worker_id: str | None = None,
) -> None:
    event = await record_execution_event(
        session,
        tenant_id=execution.tenant_id,
        execution_id=execution.id,
        workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id,
        event_type=event_type,
        status=status_value,
        retry_count=execution.retry_count,
        worker_id=worker_id,
        queue_job_id=execution.queue_job_id,
        message=message,
        payload=payload,
    )
    await session.flush()
    try:
        await publish_execution_event(
            str(execution.tenant_id),
            build_execution_event_payload(event),
        )
    except Exception:
        # Realtime fanout failures should not fail execution processing.
        return


async def process_workflow_execution_job(
    ctx: dict[str, Any], execution_id: str, tenant_id: str
) -> None:
    settings = get_settings()
    worker_id = ctx.get("worker_id", "arq-worker")
    tenant_uuid = uuid.UUID(tenant_id)

    async with AsyncSessionLocal() as session:
        execution_uuid = uuid.UUID(execution_id)
        await _set_tenant_context(session, tenant_uuid, None)
        execution = await _get_execution(session, execution_uuid, tenant_uuid)
        if execution is None:
            return

        await _set_tenant_context(session, execution.tenant_id, execution.created_by)

        if execution.status in {
            ExecutionStatus.completed,
            ExecutionStatus.cancelled,
            ExecutionStatus.failed,
        }:
            await session.commit()
            return

        if execution.cancel_requested_at is not None:
            execution.status = ExecutionStatus.cancelled
            execution.cancelled_at = datetime.now(UTC)
            execution.completed_at = datetime.now(UTC)
            execution.error_message = "Execution cancelled before worker start"
            await _record_and_publish(
                session,
                execution,
                event_type="execution_cancelled",
                status_value=execution.status.value,
                message=execution.error_message,
                worker_id=worker_id,
            )
            await session.commit()
            return

        try:
            result = await run_execution_attempt(
                session,
                execution_id=execution_uuid,
                tenant_id=execution.tenant_id,
                worker_id=worker_id,
                on_event=lambda payload: publish_execution_event(str(execution.tenant_id), payload),
            )
        except ExecutionError:
            await session.rollback()
            raise

        if result.status != ExecutionStatus.failed:
            return

        retry_number = result.retry_count + 1
        if retry_number > result.max_retries:
            await _mark_dead_letter(session, result, "max_retries_exceeded")
            await _record_and_publish(
                session,
                result,
                event_type="execution_dead_lettered",
                status_value=result.status.value,
                message="Execution reached max retries",
                payload={"reason": "max_retries_exceeded"},
                worker_id=worker_id,
            )
            await session.commit()
            return

        if await _has_completed_non_idempotent_nodes(session, result.id):
            await _mark_dead_letter(session, result, "unsafe_to_retry_non_idempotent_nodes")
            await _record_and_publish(
                session,
                result,
                event_type="execution_dead_lettered",
                status_value=result.status.value,
                message="Execution retry blocked due to non-idempotent side effects",
                payload={"reason": "unsafe_to_retry_non_idempotent_nodes"},
                worker_id=worker_id,
            )
            await session.commit()
            return

        backoff_seconds = _calculate_backoff_seconds(retry_number)
        result.retry_count = retry_number
        result.status = ExecutionStatus.retrying
        result.next_retry_at = datetime.now(UTC) + timedelta(seconds=backoff_seconds)
        result.completed_at = None
        result.error_message = None
        result.metadata_json = {
            **(result.metadata_json or {}),
            "last_retry_backoff_seconds": backoff_seconds,
        }
        await _record_and_publish(
            session,
            result,
            event_type="execution_retry_scheduled",
            status_value=result.status.value,
            message="Execution retry scheduled",
            payload={"backoff_seconds": backoff_seconds},
            worker_id=worker_id,
        )
        await session.commit()

    raise Retry(defer=backoff_seconds)


async def on_worker_startup(ctx: dict[str, Any]) -> None:
    ctx["worker_id"] = f"arq-worker-{uuid.uuid4()}"
    # Best-effort recovery of interrupted executions.
    async with AdminSessionLocal() as session:
        stale_cutoff = datetime.now(UTC) - timedelta(
            seconds=get_settings().workflow_stale_running_timeout_seconds
        )
        result = await session.execute(
            select(WorkflowExecution).where(
                WorkflowExecution.status.in_(
                    [ExecutionStatus.queued, ExecutionStatus.retrying, ExecutionStatus.running]
                )
            )
        )
        stale = result.scalars().all()
        recoverable: list[WorkflowExecution] = []
        for execution in stale:
            if (
                execution.status == ExecutionStatus.running
                and execution.last_heartbeat_at
                and execution.last_heartbeat_at > stale_cutoff
            ):
                continue
            execution.status = ExecutionStatus.queued
            execution.next_retry_at = datetime.now(UTC)
            if not execution.queue_job_id:
                execution.queue_job_id = f"wfexec:{execution.id}"
            execution.metadata_json = {
                **(execution.metadata_json or {}),
                "recovered_after_worker_restart": True,
            }
            await _record_and_publish(
                session,
                execution,
                event_type="execution_recovered",
                status_value=execution.status.value,
                message="Execution recovered after worker restart",
                payload={"previous_status": "running_or_retrying_or_queued"},
            )
            recoverable.append(execution)
        await session.commit()

        redis = ctx.get("redis")
        if redis is not None:
            for execution in recoverable:
                await redis.enqueue_job(
                    "process_workflow_execution_job",
                    str(execution.id),
                    str(execution.tenant_id),
                    _job_id=execution.queue_job_id,
                    _queue_name=get_settings().workflow_queue_name,
                )


async def on_worker_shutdown(ctx: dict[str, Any]) -> None:
    # No-op hook retained for graceful shutdown extensibility.
    _ = ctx


class WorkerSettings:
    functions = [process_workflow_execution_job]
    on_startup = on_worker_startup
    on_shutdown = on_worker_shutdown
    redis_settings = None
    max_jobs = get_settings().workflow_worker_concurrency
    queue_name = get_settings().workflow_queue_name
