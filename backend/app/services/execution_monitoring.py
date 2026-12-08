from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.models.workflow import (
    ExecutionEvent,
    ExecutionStatus,
    NodeExecution,
    NodeExecutionStatus,
    Workflow,
    WorkflowExecution,
)

SENSITIVE_KEYS = {
    "password",
    "secret",
    "token",
    "api_key",
    "authorization",
    "cookie",
    "jwt",
    "bearer",
    "credential",
}


def mask_sensitive_data(value: Any) -> Any:
    if isinstance(value, dict):
        masked: dict[str, Any] = {}
        for key, inner in value.items():
            lower_key = key.lower()
            if any(s in lower_key for s in SENSITIVE_KEYS):
                masked[key] = "***"
            else:
                masked[key] = mask_sensitive_data(inner)
        return masked
    if isinstance(value, list):
        return [mask_sensitive_data(v) for v in value]
    return value


def estimate_token_cost_usd(
    token_usage: dict[str, Any] | None,
    *,
    input_per_1k: Decimal | None,
    output_per_1k: Decimal | None,
) -> float | None:
    if not token_usage or input_per_1k is None or output_per_1k is None:
        return None

    input_tokens = int(token_usage.get("prompt_tokens") or token_usage.get("input_tokens") or 0)
    output_tokens = int(token_usage.get("completion_tokens") or token_usage.get("output_tokens") or 0)

    cost = (Decimal(input_tokens) / Decimal(1000)) * input_per_1k + (
        Decimal(output_tokens) / Decimal(1000)
    ) * output_per_1k
    return float(cost)


def aggregate_token_usage(execution: WorkflowExecution) -> dict[str, int]:
    metadata = execution.metadata_json or {}
    usage = metadata.get("token_usage")
    if isinstance(usage, dict):
        return {
            "input_tokens": int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
        }

    total = 0
    for node in execution.node_executions:
        if not isinstance(node.output_data, dict):
            continue
        node_usage = node.output_data.get("token_usage")
        if isinstance(node_usage, dict):
            total += int(node_usage.get("total_tokens") or 0)
    return {"input_tokens": 0, "output_tokens": 0, "total_tokens": total}


def derive_current_node_id(execution: WorkflowExecution) -> str | None:
    running_nodes = [n for n in execution.node_executions if n.status == NodeExecutionStatus.running]
    if running_nodes:
        return running_nodes[-1].node_id

    completed_nodes = [n for n in execution.node_executions if n.completed_at]
    if completed_nodes:
        completed_nodes.sort(key=lambda n: n.completed_at or datetime.min.replace(tzinfo=UTC))
        return completed_nodes[-1].node_id
    return None


def build_execution_summary_payload(execution: WorkflowExecution) -> dict[str, Any]:
    return {
        "id": execution.id,
        "workflow_id": execution.workflow_id,
        "workflow_version_id": execution.workflow_version_id,
        "status": execution.status.value,
        "queue_job_id": execution.queue_job_id,
        "retry_count": execution.retry_count,
        "max_retries": execution.max_retries,
        "timeout_seconds": execution.timeout_seconds,
        "cancel_requested_at": execution.cancel_requested_at,
        "started_at": execution.started_at,
        "completed_at": execution.completed_at,
        "created_at": execution.created_at,
    }


def build_execution_detail_payload(execution: WorkflowExecution) -> dict[str, Any]:
    usage = aggregate_token_usage(execution)
    settings = get_settings()
    estimated_cost = estimate_token_cost_usd(
        usage,
        input_per_1k=settings.openai_input_cost_per_1k_tokens,
        output_per_1k=settings.openai_output_cost_per_1k_tokens,
    )

    workflow_name = None
    workflow_version_number = None
    if execution.workflow_version is not None:
        workflow_version_number = execution.workflow_version.version
        if execution.workflow_version.workflow is not None:
            workflow_name = execution.workflow_version.workflow.name

    return {
        **build_execution_summary_payload(execution),
        "input_data": mask_sensitive_data(execution.input_data),
        "output_data": mask_sensitive_data(execution.output_data),
        "error_message": safe_user_error_message(execution.error_message),
        "next_retry_at": execution.next_retry_at,
        "dead_lettered_at": execution.dead_lettered_at,
        "worker_id": execution.worker_id,
        "metadata_json": mask_sensitive_data(execution.metadata_json or {}),
        "workflow_name": workflow_name,
        "workflow_version_number": workflow_version_number,
        "current_node_id": derive_current_node_id(execution),
        "token_usage": usage,
        "estimated_cost_usd": estimated_cost,
        "node_executions": [enrich_node_execution(n) for n in execution.node_executions],
    }


def build_execution_event_payload(event: ExecutionEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "execution_id": event.execution_id,
        "workflow_id": event.workflow_id,
        "workflow_version_id": event.workflow_version_id,
        "event_type": event.event_type,
        "status": event.status,
        "node_id": event.node_id,
        "node_type": event.node_type,
        "retry_count": event.retry_count,
        "worker_id": event.worker_id,
        "queue_job_id": event.queue_job_id,
        "correlation_id": event.correlation_id,
        "message": event.message,
        "payload_json": mask_sensitive_data(event.payload_json or {}),
        "created_at": event.created_at,
    }


async def record_execution_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    execution_id: UUID,
    workflow_id: UUID,
    workflow_version_id: UUID,
    event_type: str,
    status: str | None = None,
    node_id: str | None = None,
    node_type: str | None = None,
    retry_count: int | None = None,
    worker_id: str | None = None,
    queue_job_id: str | None = None,
    correlation_id: str | None = None,
    message: str | None = None,
    payload: dict[str, Any] | None = None,
) -> ExecutionEvent:
    event = ExecutionEvent(
        tenant_id=tenant_id,
        execution_id=execution_id,
        workflow_id=workflow_id,
        workflow_version_id=workflow_version_id,
        event_type=event_type,
        status=status,
        node_id=node_id,
        node_type=node_type,
        retry_count=retry_count,
        worker_id=worker_id,
        queue_job_id=queue_job_id,
        correlation_id=correlation_id,
        message=message,
        payload_json=mask_sensitive_data(payload or {}),
    )
    db.add(event)
    await db.flush()
    return event


async def list_execution_events(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    execution_id: UUID,
    after_event_id: int | None = None,
    limit: int = 200,
) -> list[ExecutionEvent]:
    query = select(ExecutionEvent).where(
        ExecutionEvent.tenant_id == tenant_id,
        ExecutionEvent.execution_id == execution_id,
    )
    if after_event_id is not None:
        query = query.where(ExecutionEvent.id > after_event_id)

    query = query.order_by(ExecutionEvent.id.asc()).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


async def list_retry_history(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    workflow_id: UUID,
    created_by: UUID | None,
    limit: int = 20,
) -> list[WorkflowExecution]:
    query = (
        select(WorkflowExecution)
        .where(
            WorkflowExecution.tenant_id == tenant_id,
            WorkflowExecution.workflow_id == workflow_id,
        )
        .order_by(WorkflowExecution.created_at.desc())
        .limit(limit)
    )
    if created_by:
        query = query.where(WorkflowExecution.created_by == created_by)
    result = await db.execute(query)
    return result.scalars().all()


async def get_execution_overview(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    from_ts: datetime | None = None,
    to_ts: datetime | None = None,
) -> dict[str, Any]:
    conditions = [WorkflowExecution.tenant_id == tenant_id]
    if from_ts:
        conditions.append(WorkflowExecution.created_at >= from_ts)
    if to_ts:
        conditions.append(WorkflowExecution.created_at <= to_ts)

    base_filter = and_(*conditions)

    result = await db.execute(
        select(
            func.count(WorkflowExecution.id).label("total"),
            func.count().filter(WorkflowExecution.status == ExecutionStatus.running).label("running"),
            func.count().filter(WorkflowExecution.status == ExecutionStatus.completed).label("completed"),
            func.count().filter(WorkflowExecution.status == ExecutionStatus.failed).label("failed"),
            func.count().filter(WorkflowExecution.status == ExecutionStatus.queued).label("queued"),
            func.count().filter(WorkflowExecution.status == ExecutionStatus.retrying).label("retrying"),
            func.count().filter(WorkflowExecution.status == ExecutionStatus.cancelled).label("cancelled"),
        ).where(base_filter)
    )
    row = result.one()

    recent_result = await db.execute(
        select(WorkflowExecution)
        .where(base_filter)
        .order_by(WorkflowExecution.created_at.desc())
        .limit(10)
    )

    recent = [build_execution_summary_payload(e) for e in recent_result.scalars().all()]

    return {
        "total": row.total,
        "running": row.running,
        "completed": row.completed,
        "failed": row.failed,
        "queued": row.queued,
        "retrying": row.retrying,
        "cancelled": row.cancelled,
        "recent": recent,
    }


async def list_execution_history(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    page: int,
    page_size: int,
    status: str | None = None,
    workflow_id: UUID | None = None,
    agent_id: UUID | None = None,
    q: str | None = None,
    from_ts: datetime | None = None,
    to_ts: datetime | None = None,
) -> tuple[list[WorkflowExecution], int]:
    filters = [WorkflowExecution.tenant_id == tenant_id]

    if status:
        try:
            filters.append(WorkflowExecution.status == ExecutionStatus(status))
        except ValueError:
            filters.append(WorkflowExecution.status == ExecutionStatus.failed)
            filters.append(WorkflowExecution.id == None)  # pragma: no cover
    if workflow_id:
        filters.append(WorkflowExecution.workflow_id == workflow_id)
    if from_ts:
        filters.append(WorkflowExecution.created_at >= from_ts)
    if to_ts:
        filters.append(WorkflowExecution.created_at <= to_ts)

    if q:
        like_q = f"%{q}%"
        filters.append(
            or_(
                cast(WorkflowExecution.id, String).ilike(like_q),
                Workflow.name.ilike(like_q),
            )
        )

    query = (
        select(WorkflowExecution)
        .options(selectinload(WorkflowExecution.node_executions))
        .join(Workflow, Workflow.id == WorkflowExecution.workflow_id)
        .where(and_(*filters))
        .order_by(WorkflowExecution.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )

    count_query = (
        select(func.count(WorkflowExecution.id))
        .join(Workflow, Workflow.id == WorkflowExecution.workflow_id)
        .where(and_(*filters))
    )

    rows = (await db.execute(query)).scalars().all()
    total = int((await db.execute(count_query)).scalar() or 0)

    if agent_id:
        filtered: list[WorkflowExecution] = []
        for execution in rows:
            metadata_raw = execution.metadata_json or {}
            serialized = json.dumps(metadata_raw)
            if str(agent_id) in serialized:
                filtered.append(execution)
        rows = filtered

    return rows, total


def enrich_node_execution(node: NodeExecution) -> dict[str, Any]:
    return {
        "id": str(node.id),
        "node_id": node.node_id,
        "node_type": node.node_type,
        "status": node.status.value,
        "input_data": mask_sensitive_data(node.input_data),
        "output_data": mask_sensitive_data(node.output_data),
        "error_message": node.error_message,
        "started_at": node.started_at,
        "completed_at": node.completed_at,
        "duration_ms": node.duration_ms,
        "created_at": node.created_at,
    }


def safe_user_error_message(error_message: str | None) -> str | None:
    if not error_message:
        return None
    lowered = error_message.lower()
    if "traceback" in lowered or "sqlalchemy" in lowered:
        return "Execution failed. See execution logs for details."
    return error_message
