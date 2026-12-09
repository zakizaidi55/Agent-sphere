import uuid
from datetime import UTC, datetime
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import AsyncSessionLocal, get_db
from app.core.authorization import require_permission, require_permission_for_stream
from app.core.tenant_context import TenantContext
from app.engine.executor import (
    ExecutionError,
    _restore_tenant_context,
    create_retry_execution,
)
from app.models.workflow import ExecutionStatus, WorkflowExecution, WorkflowVersion
from app.schemas.execution import (
    ExecutionEventRead,
    ExecutionHistoryRead,
    ExecutionOverviewRead,
    NodeExecutionRead,
    WorkflowExecutionDetail,
    WorkflowExecutionSummary,
)
from app.services.execution_events_bus import publish_execution_event, subscribe_execution_events
from app.services.execution_monitoring import (
    build_execution_detail_payload,
    build_execution_event_payload,
    build_execution_summary_payload,
    get_execution_overview,
    list_execution_events,
    list_execution_history,
    record_execution_event,
)
from app.workers.queue import enqueue_workflow_execution_job

router = APIRouter(prefix="/executions", tags=["executions"])


async def _get_owned_execution(
    db: AsyncSession, execution_id: uuid.UUID, tenant_id: uuid.UUID
) -> WorkflowExecution:
    result = await db.execute(
        select(WorkflowExecution)
        .options(
            selectinload(WorkflowExecution.node_executions),
            selectinload(WorkflowExecution.workflow_version).selectinload(WorkflowVersion.workflow),
        )
        .where(
            WorkflowExecution.id == execution_id,
            WorkflowExecution.tenant_id == tenant_id,
        )
    )
    execution = result.scalar_one_or_none()
    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Execution not found"
        )
    return execution


def _sse_event(event_name: str, data: dict, event_id: int | None = None) -> str:
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_name}")
    lines.append(f"data: {json.dumps(data, default=str)}")
    lines.append("")
    return "\n".join(lines)


@router.get("/overview", response_model=ExecutionOverviewRead)
async def execution_overview(
    from_ts: datetime | None = Query(default=None, alias="from"),
    to_ts: datetime | None = Query(default=None, alias="to"),
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> ExecutionOverviewRead:
    overview = await get_execution_overview(
        db,
        tenant_id=tenant_ctx.tenant_id,
        from_ts=from_ts,
        to_ts=to_ts,
    )
    recent = [WorkflowExecutionSummary.model_validate(item) for item in overview.pop("recent")]
    return ExecutionOverviewRead(**overview, recent=recent)


@router.get("/history", response_model=ExecutionHistoryRead)
async def execution_history(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    workflow_id: uuid.UUID | None = Query(default=None),
    agent_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None),
    from_ts: datetime | None = Query(default=None, alias="from"),
    to_ts: datetime | None = Query(default=None, alias="to"),
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> ExecutionHistoryRead:
    rows, total = await list_execution_history(
        db,
        tenant_id=tenant_ctx.tenant_id,
        page=page,
        page_size=page_size,
        status=status_filter,
        workflow_id=workflow_id,
        agent_id=agent_id,
        q=q,
        from_ts=from_ts,
        to_ts=to_ts,
    )
    items = [WorkflowExecutionSummary.model_validate(build_execution_summary_payload(r)) for r in rows]
    return ExecutionHistoryRead(items=items, page=page, pageSize=page_size, total=total)


@router.get("", response_model=list[WorkflowExecutionSummary])
async def list_executions(
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> list[WorkflowExecutionSummary]:
    result = await db.execute(
        select(WorkflowExecution)
        .where(WorkflowExecution.tenant_id == tenant_ctx.tenant_id)
        .order_by(WorkflowExecution.created_at.desc())
    )
    return [
        WorkflowExecutionSummary.model_validate(e) for e in result.scalars().all()
    ]


@router.get("/stream")
async def stream_execution_events(
    request: Request,
    execution_id: uuid.UUID | None = Query(default=None),
    after_event_id: int | None = Query(default=None),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    tenant_ctx: TenantContext = Depends(require_permission_for_stream("workflow:read")),
) -> StreamingResponse:
    if after_event_id is None and last_event_id:
        try:
            after_event_id = int(last_event_id)
        except ValueError:
            after_event_id = None

    async def _stream() -> AsyncIterator[str]:
        local_after = after_event_id
        async with AsyncSessionLocal() as db:
            if execution_id is not None:
                await _get_owned_execution(db, execution_id, tenant_ctx.tenant_id)
                backlog = await list_execution_events(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    execution_id=execution_id,
                    after_event_id=local_after,
                    limit=500,
                )
                for event in backlog:
                    payload = build_execution_event_payload(event)
                    local_after = event.id
                    yield _sse_event("execution_event", payload, event_id=event.id)

        async for message in subscribe_execution_events(str(tenant_ctx.tenant_id)):
            if await request.is_disconnected():
                break

            if message.get("event_type") == "heartbeat":
                yield _sse_event("heartbeat", {"ts": datetime.now(UTC).isoformat()})
                continue

            try:
                msg_execution_id = uuid.UUID(str(message.get("execution_id")))
            except Exception:
                continue

            if execution_id is not None and msg_execution_id != execution_id:
                continue

            event_pk = message.get("id")
            if isinstance(event_pk, int):
                if local_after is not None and event_pk <= local_after:
                    continue
                local_after = event_pk
            yield _sse_event("execution_event", message, event_id=event_pk)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{execution_id}", response_model=WorkflowExecutionDetail)
async def get_execution(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> WorkflowExecutionDetail:
    execution = await _get_owned_execution(db, execution_id, tenant_ctx.tenant_id)
    payload = build_execution_detail_payload(execution)
    return WorkflowExecutionDetail.model_validate(payload)


@router.get("/{execution_id}/events", response_model=list[ExecutionEventRead])
async def get_execution_events(
    execution_id: uuid.UUID,
    after_event_id: int | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> list[ExecutionEventRead]:
    await _get_owned_execution(db, execution_id, tenant_ctx.tenant_id)
    events = await list_execution_events(
        db,
        tenant_id=tenant_ctx.tenant_id,
        execution_id=execution_id,
        after_event_id=after_event_id,
        limit=limit,
    )
    return [ExecutionEventRead.model_validate(build_execution_event_payload(e)) for e in events]


@router.get("/{execution_id}/nodes", response_model=list[NodeExecutionRead])
async def get_execution_nodes(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> list[NodeExecutionRead]:
    execution = await _get_owned_execution(db, execution_id, tenant_ctx.tenant_id)
    return [NodeExecutionRead.model_validate(n) for n in execution.node_executions]


@router.post("/{execution_id}/cancel", response_model=WorkflowExecutionSummary)
async def cancel_execution(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:execute")),
) -> WorkflowExecutionSummary:
    execution = await _get_owned_execution(db, execution_id, tenant_ctx.tenant_id)

    if execution.status in {ExecutionStatus.completed, ExecutionStatus.failed, ExecutionStatus.cancelled}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Execution is already in a terminal state",
        )

    now = datetime.now(UTC)
    execution.cancel_requested_at = now
    execution.metadata_json = {
        **(execution.metadata_json or {}),
        "cancel_requested_by": str(tenant_ctx.user_id),
    }

    after_commit = []
    if execution.status in {ExecutionStatus.queued, ExecutionStatus.retrying}:
        execution.status = ExecutionStatus.cancelled
        execution.cancelled_at = now
        execution.completed_at = now
        execution.error_message = "Execution cancelled"
        # cancelled before a worker started it: never counted against the plan
        from app.billing.quota import release_reservation

        await release_reservation(db, tenant_ctx.tenant_id, f"wfexec:{execution.id}")
    elif execution.status == ExecutionStatus.waiting_approval:
        # Paused at a human approval: nothing is running, so cancel directly.
        # Cancelling the pending approval request(s) also cancels the
        # execution and drops its checkpoints.
        from app.services.approval_service import cancel_pending_for_execution

        after_commit = await cancel_pending_for_execution(db, execution, tenant_ctx.user_id)
        await db.refresh(execution)

    event = await record_execution_event(
        db,
        tenant_id=tenant_ctx.tenant_id,
        execution_id=execution.id,
        workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id,
        event_type="execution_cancel_requested",
        status=execution.status.value,
        retry_count=execution.retry_count,
        queue_job_id=execution.queue_job_id,
        message="Execution cancellation requested",
    )

    await db.flush()
    await db.commit()
    await _restore_tenant_context(db, tenant_ctx.tenant_id)
    await db.refresh(execution)
    await publish_execution_event(
        str(tenant_ctx.tenant_id),
        build_execution_event_payload(event),
    )
    if after_commit:
        from app.services.approval_service import run_after_commit

        await run_after_commit(after_commit)
    return WorkflowExecutionSummary.model_validate(execution)


@router.post("/{execution_id}/retry", response_model=WorkflowExecutionSummary)
async def retry_execution(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:execute")),
) -> WorkflowExecutionSummary:
    source = await _get_owned_execution(db, execution_id, tenant_ctx.tenant_id)

    try:
        execution = await create_retry_execution(
            db,
            source_execution=source,
            user_id=tenant_ctx.user_id,
        )
    except ExecutionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    try:
        retry_event = await record_execution_event(
            db,
            tenant_id=tenant_ctx.tenant_id,
            execution_id=execution.id,
            workflow_id=execution.workflow_id,
            workflow_version_id=execution.workflow_version_id,
            event_type="execution_retry_queued",
            status=execution.status.value,
            retry_count=execution.retry_count,
            queue_job_id=execution.queue_job_id,
            message="Retry execution queued",
            payload={"source_execution_id": str(source.id)},
        )
        await db.commit()
        await publish_execution_event(
            str(tenant_ctx.tenant_id),
            build_execution_event_payload(retry_event),
        )

        await enqueue_workflow_execution_job(
            str(execution.id),
            tenant_id=str(tenant_ctx.tenant_id),
            job_id=execution.queue_job_id or f"wfexec:{execution.id}",
        )
    except Exception as exc:
        execution.status = ExecutionStatus.failed
        execution.error_message = f"Failed to enqueue retry job: {exc}"
        failed_event = await record_execution_event(
            db,
            tenant_id=tenant_ctx.tenant_id,
            execution_id=execution.id,
            workflow_id=execution.workflow_id,
            workflow_version_id=execution.workflow_version_id,
            event_type="execution_retry_enqueue_failed",
            status=execution.status.value,
            retry_count=execution.retry_count,
            queue_job_id=execution.queue_job_id,
            message="Failed to enqueue retry execution",
            payload={"error": str(exc)},
        )
        await db.flush()
        await db.commit()
        await publish_execution_event(
            str(tenant_ctx.tenant_id),
            build_execution_event_payload(failed_event),
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to enqueue retry execution",
        ) from exc

    return WorkflowExecutionSummary.model_validate(execution)
