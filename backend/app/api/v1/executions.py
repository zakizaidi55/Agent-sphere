import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.authorization import require_permission
from app.core.tenant_context import TenantContext
from app.engine.executor import ExecutionError, create_retry_execution
from app.models.workflow import ExecutionStatus, WorkflowExecution
from app.schemas.execution import (
    NodeExecutionRead,
    WorkflowExecutionDetail,
    WorkflowExecutionSummary,
)
from app.workers.queue import enqueue_workflow_execution_job

router = APIRouter(prefix="/executions", tags=["executions"])


async def _get_owned_execution(
    db: AsyncSession, execution_id: uuid.UUID, tenant_id: uuid.UUID
) -> WorkflowExecution:
    result = await db.execute(
        select(WorkflowExecution)
        .options(selectinload(WorkflowExecution.node_executions))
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


@router.get("/{execution_id}", response_model=WorkflowExecutionDetail)
async def get_execution(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> WorkflowExecutionDetail:
    execution = await _get_owned_execution(db, execution_id, tenant_ctx.tenant_id)
    return WorkflowExecutionDetail.model_validate(execution)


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

    if execution.status in {ExecutionStatus.queued, ExecutionStatus.retrying}:
        execution.status = ExecutionStatus.cancelled
        execution.cancelled_at = now
        execution.completed_at = now
        execution.error_message = "Execution cancelled"

    await db.flush()
    await db.commit()
    await db.refresh(execution)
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
        await enqueue_workflow_execution_job(
            str(execution.id),
            tenant_id=str(tenant_ctx.tenant_id),
            job_id=execution.queue_job_id or f"wfexec:{execution.id}",
        )
    except Exception as exc:
        execution.status = ExecutionStatus.failed
        execution.error_message = f"Failed to enqueue retry job: {exc}"
        await db.flush()
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to enqueue retry execution",
        ) from exc

    return WorkflowExecutionSummary.model_validate(execution)
