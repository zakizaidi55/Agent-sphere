"""Execution service: workflow run orchestration primitives.

Milestone 8 switches workflow execution to Redis-backed background
workers. This module now provides:
        - queued execution record creation
        - single-attempt execution for worker jobs
        - safe state transition helpers
"""

import logging
import uuid
import asyncio
from datetime import UTC, datetime
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from langgraph.types import Command

from app.engine.checkpointer import PostgresCheckpointSaver, delete_checkpoints
from app.engine.compiler import compile_workflow
from app.engine import node_executors as _node_executors  # noqa: F401  (registers executors)
from app.engine.node_executors.base import NodeExecutionError
from app.engine.state import new_execution_state
from app.engine.validation import (
    TRIGGER_DECLARATION_NODE_TYPES,
    validate_workflow_definition,
)
from app.models.workflow import (
    ExecutionStatus,
    NodeExecution,
    NodeExecutionStatus,
    Workflow,
    WorkflowExecution,
    WorkflowStatus,
    WorkflowVersion,
)
from app.schemas.workflow import WorkflowDefinition
from app.services.execution_monitoring import (
    build_execution_event_payload,
    record_execution_event,
)


async def _restore_tenant_context(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """`set_config(..., is_local=true)` is cleared by `commit()`. Under the
    RLS-enforced app role the committed row is invisible again until the
    tenant context is re-applied, so every read-after-commit (refresh, event
    inserts) must restore it first."""
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :t, true)"),
        {"t": str(tenant_id)},
    )


LOGGER = logging.getLogger("agentsphere.engine")


class ExecutionError(Exception):
    """Raised for execution requests that are rejected before any node
    runs (ownership, missing publish, invalid definition, oversized
    input, ...). Callers map this to an appropriate HTTP status."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class ExecutionCancelledError(NodeExecutionError):
    """Raised when a cancellation request is observed during execution."""


def _to_json_safe(value: Any) -> Any:
    """Best-effort conversion of node executor output into JSONB-safe
    data (executors should already return plain dict/str/number/bool/
    None, but this guards against stray non-serializable values, e.g. an
    unexpected object slipping through from a provider SDK)."""
    try:
        import json

        json.dumps(value)
        return value
    except TypeError:
        return str(value)


async def get_owned_workflow_with_versions(
    db: AsyncSession, workflow_id: uuid.UUID, tenant_id: uuid.UUID
) -> Workflow | None:
    result = await db.execute(
        select(Workflow)
        .options(selectinload(Workflow.versions))
        .where(Workflow.id == workflow_id, Workflow.tenant_id == tenant_id)
    )
    return result.scalar_one_or_none()


def _assert_transition(current: ExecutionStatus, new: ExecutionStatus) -> None:
    allowed: dict[ExecutionStatus, set[ExecutionStatus]] = {
        ExecutionStatus.queued: {
            ExecutionStatus.running,
            ExecutionStatus.cancelled,
            ExecutionStatus.failed,
            ExecutionStatus.retrying,
        },
        ExecutionStatus.retrying: {
            ExecutionStatus.running,
            ExecutionStatus.cancelled,
            ExecutionStatus.failed,
        },
        ExecutionStatus.running: {
            ExecutionStatus.completed,
            ExecutionStatus.failed,
            ExecutionStatus.cancelled,
            ExecutionStatus.retrying,
            ExecutionStatus.waiting_approval,
        },
        ExecutionStatus.waiting_approval: {
            ExecutionStatus.queued,  # decision recorded -> resume
            ExecutionStatus.cancelled,
            ExecutionStatus.failed,
        },
        ExecutionStatus.completed: set(),
        ExecutionStatus.failed: set(),
        ExecutionStatus.cancelled: set(),
    }
    if current != new and new not in allowed[current]:
        raise ExecutionError(
            f"Invalid execution status transition: {current.value} -> {new.value}",
            status_code=409,
        )


def _to_worker_id(execution_id: uuid.UUID) -> str:
    return f"wfexec:{execution_id}"


async def _resolve_published_version(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> tuple[Workflow, WorkflowVersion, WorkflowDefinition]:
    workflow = await get_owned_workflow_with_versions(db, workflow_id, tenant_id)
    if workflow is None:
        raise ExecutionError("Workflow not found", status_code=404)

    if workflow.status != WorkflowStatus.published or workflow.published_version_number is None:
        raise ExecutionError("Workflow has no published version to execute")

    version: WorkflowVersion | None = next(
        (
            v
            for v in workflow.versions
            if v.version == workflow.published_version_number
            and v.status == WorkflowStatus.published
        ),
        None,
    )
    if version is None:
        raise ExecutionError("Published version record is missing or inconsistent")

    definition = WorkflowDefinition.model_validate(version.definition)
    validation = validate_workflow_definition(definition, require_executable=True)
    if not validation.valid:
        raise ExecutionError(
            "Published workflow definition failed validation: "
            + "; ".join(e.message for e in validation.errors)
        )

    return workflow, version, definition


async def create_queued_execution(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    workflow_id: uuid.UUID,
    input_data: dict[str, Any],
    max_input_bytes: int,
    max_retries: int,
    timeout_seconds: int,
    idempotency_key: str | None = None,
    metadata: dict[str, Any] | None = None,
    commit: bool = True,
) -> WorkflowExecution:
    import json

    if len(json.dumps(input_data).encode("utf-8")) > max_input_bytes:
        raise ExecutionError(
            f"input_data exceeds the maximum allowed size of {max_input_bytes} bytes"
        )

    _, version, _ = await _resolve_published_version(
        db, tenant_id=tenant_id, workflow_id=workflow_id
    )

    if idempotency_key:
        existing_result = await db.execute(
            select(WorkflowExecution)
            .where(
                WorkflowExecution.tenant_id == tenant_id,
                WorkflowExecution.workflow_id == workflow_id,
                WorkflowExecution.idempotency_key == idempotency_key,
            )
            .order_by(WorkflowExecution.created_at.desc())
            .limit(1)
        )
        existing = existing_result.scalar_one_or_none()
        if existing is not None:
            return existing

    # Plan quota: reserve one workflow execution *before* anything is added to the session, so a
    # rejection leaves no half-created row behind. Counted (committed) when a worker starts it.
    new_id = uuid.uuid4()
    from app.billing import quota

    await quota.reserve(db, tenant_id, "workflow_executions", 1, key=f"wfexec:{new_id}", resource_id=str(new_id))

    execution = WorkflowExecution(
        id=new_id,
        tenant_id=tenant_id,
        workflow_id=workflow_id,
        workflow_version_id=version.id,
        status=ExecutionStatus.queued,
        input_data=input_data,
        created_by=user_id,
        retry_count=0,
        max_retries=max_retries,
        timeout_seconds=timeout_seconds,
        queue_job_id=_to_worker_id(uuid.uuid4()),
        idempotency_key=idempotency_key,
        metadata_json=dict(metadata or {}),
    )
    db.add(execution)
    await db.flush()
    execution.queue_job_id = _to_worker_id(execution.id)
    await db.flush()
    if commit:
        await db.commit()
        await _restore_tenant_context(db, execution.tenant_id)
        await db.refresh(execution)
    return execution


async def create_retry_execution(
    db: AsyncSession,
    *,
    source_execution: WorkflowExecution,
    user_id: uuid.UUID,
) -> WorkflowExecution:
    if source_execution.status not in {ExecutionStatus.failed, ExecutionStatus.cancelled}:
        raise ExecutionError("Execution is not eligible for retry", status_code=409)

    from app.billing import quota

    new_id = uuid.uuid4()
    await quota.reserve(db, source_execution.tenant_id, "workflow_executions", 1, key=f"wfexec:{new_id}",
                        resource_id=str(new_id))
    retry_execution = WorkflowExecution(
        id=new_id,
        tenant_id=source_execution.tenant_id,
        workflow_id=source_execution.workflow_id,
        workflow_version_id=source_execution.workflow_version_id,
        status=ExecutionStatus.queued,
        input_data=source_execution.input_data,
        created_by=user_id,
        retry_count=0,
        max_retries=source_execution.max_retries,
        timeout_seconds=source_execution.timeout_seconds,
        queue_job_id=_to_worker_id(uuid.uuid4()),
        metadata_json={
            "retried_from_execution_id": str(source_execution.id),
            "source_retry_count": source_execution.retry_count,
        },
    )
    db.add(retry_execution)
    await db.flush()
    retry_execution.queue_job_id = _to_worker_id(retry_execution.id)
    await db.flush()
    await db.commit()
    await _restore_tenant_context(db, retry_execution.tenant_id)
    await db.refresh(retry_execution)
    return retry_execution


async def run_execution_attempt(
    db: AsyncSession,
    *,
    execution_id: uuid.UUID,
    tenant_id: uuid.UUID,
    worker_id: str,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> WorkflowExecution:
    result = await db.execute(
        select(WorkflowExecution)
        .options(selectinload(WorkflowExecution.workflow_version))
        .where(
            WorkflowExecution.id == execution_id,
            WorkflowExecution.tenant_id == tenant_id,
        )
    )
    execution = result.scalar_one_or_none()
    if execution is None:
        raise ExecutionError("Execution not found", status_code=404)

    async def _record_event(
        event_type: str,
        *,
        status_value: str | None = None,
        node_id: str | None = None,
        node_type: str | None = None,
        message: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        event = await record_execution_event(
            db,
            tenant_id=execution.tenant_id,
            execution_id=execution.id,
            workflow_id=execution.workflow_id,
            workflow_version_id=execution.workflow_version_id,
            event_type=event_type,
            status=status_value,
            node_id=node_id,
            node_type=node_type,
            retry_count=execution.retry_count,
            worker_id=worker_id,
            queue_job_id=execution.queue_job_id,
            message=message,
            payload=payload,
        )
        if on_event is not None:
            await on_event(build_execution_event_payload(event))

    if execution.status in {
        ExecutionStatus.completed,
        ExecutionStatus.failed,
        ExecutionStatus.cancelled,
        # A duplicate/late job for an execution that is already paused is a
        # no-op: only an approval decision (-> queued) can move it forward.
        ExecutionStatus.waiting_approval,
    }:
        return execution

    if execution.cancel_requested_at is not None:
        _assert_transition(execution.status, ExecutionStatus.cancelled)
        execution.status = ExecutionStatus.cancelled
        execution.cancelled_at = datetime.now(UTC)
        execution.completed_at = datetime.now(UTC)
        execution.error_message = "Execution cancelled before start"
        await _record_event(
            "execution_cancelled",
            status_value=execution.status.value,
            message="Execution cancelled before start",
        )
        await db.commit()
        await _restore_tenant_context(db, execution.tenant_id)
        await db.refresh(execution)
        return execution

    resume_request = (execution.metadata_json or {}).get("resume")
    is_resume = bool(resume_request)

    _assert_transition(execution.status, ExecutionStatus.running)
    execution.status = ExecutionStatus.running
    execution.worker_id = worker_id
    execution.next_retry_at = None
    execution.error_message = None
    if execution.started_at is None:
        execution.started_at = datetime.now(UTC)
    execution.last_heartbeat_at = datetime.now(UTC)
    await _record_event(
        "execution_resumed" if is_resume else "execution_started",
        status_value=execution.status.value,
        message="Worker resumed execution after approval" if is_resume else "Worker started execution",
    )

    # Fresh attempts re-run the graph from scratch for this execution id, so
    # stale node rows from prior attempts must be cleared first. A *resume*
    # continues from the persisted checkpoint and must keep them.
    if not is_resume:
        await db.execute(
            delete(NodeExecution).where(NodeExecution.execution_id == execution.id)
        )
    await db.flush()

    definition = WorkflowDefinition.model_validate(execution.workflow_version.definition)
    validation = validate_workflow_definition(definition, require_executable=True)
    if not validation.valid:
        execution.status = ExecutionStatus.failed
        execution.completed_at = datetime.now(UTC)
        execution.error_message = (
            "Published workflow definition failed validation: "
            + "; ".join(e.message for e in validation.errors)
        )
        await db.commit()
        await _restore_tenant_context(db, execution.tenant_id)
        await db.refresh(execution)
        return execution

    # Only workflows with an approval node get a (persistent) checkpointer;
    # every other workflow runs exactly as before.
    # Managed agent nodes may pause for a tool-call approval, so they get one too.
    has_approval = any(
        n.type == "human_approval" or (n.type == "ai_agent" and (n.config or {}).get("agent_id"))
        for n in definition.nodes
    )
    saver: PostgresCheckpointSaver | None = None
    if has_approval:
        saver = PostgresCheckpointSaver(db, tenant_id, execution.id)
        if is_resume:
            await saver.load()
        else:
            await delete_checkpoints(db, execution.id)
            from app.services.approval_service import cancel_stale_approvals

            await cancel_stale_approvals(db, execution)
        await db.flush()

    node_execution_rows: dict[str, NodeExecution] = {}
    if is_resume:
        existing_rows = await db.execute(
            select(NodeExecution).where(NodeExecution.execution_id == execution.id)
        )
        node_execution_rows = {r.node_id: r for r in existing_rows.scalars()}

    async def on_node_start(node_id: str, node_type: str, input_snapshot: dict) -> None:
        await db.refresh(execution, attribute_names=["cancel_requested_at"])
        if execution.cancel_requested_at is not None:
            raise ExecutionCancelledError("Execution cancelled")

        if node_id in node_execution_rows:
            # Re-entry of a paused node on resume: reuse its row (the
            # (execution, node) pair is unique) instead of creating a new one.
            row = node_execution_rows[node_id]
            row.status = NodeExecutionStatus.running
            row.started_at = datetime.now(UTC)
            execution.last_heartbeat_at = datetime.now(UTC)
            await _record_event(
                "node_resumed",
                status_value=execution.status.value,
                node_id=node_id,
                node_type=node_type,
                message=f"Node {node_id} resumed",
            )
            return

        row = NodeExecution(
            tenant_id=tenant_id,
            execution_id=execution.id,
            node_id=node_id,
            node_type=node_type,
            status=NodeExecutionStatus.running,
            input_data=_to_json_safe(input_snapshot),
            started_at=datetime.now(UTC),
        )
        db.add(row)
        await db.flush()
        node_execution_rows[node_id] = row
        execution.last_heartbeat_at = datetime.now(UTC)
        await _record_event(
            "node_started",
            status_value=execution.status.value,
            node_id=node_id,
            node_type=node_type,
            message=f"Node {node_id} started",
            payload={"input": input_snapshot},
        )

    async def on_node_complete(
        node_id: str, output: dict | None, error: str | None
    ) -> None:
        row = node_execution_rows[node_id]
        row.completed_at = datetime.now(UTC)
        if row.started_at and row.completed_at:
            row.duration_ms = int(
                (row.completed_at - row.started_at).total_seconds() * 1000
            )
        if error:
            row.status = NodeExecutionStatus.failed
            row.error_message = error
        else:
            row.status = NodeExecutionStatus.completed
            row.output_data = _to_json_safe(output)
        execution.last_heartbeat_at = datetime.now(UTC)
        await _record_event(
            "node_completed" if not error else "node_failed",
            status_value=execution.status.value,
            node_id=node_id,
            node_type=row.node_type,
            message=(f"Node {node_id} completed" if not error else f"Node {node_id} failed"),
            payload={"output": output, "error": error, "duration_ms": row.duration_ms},
        )
        await db.flush()

    async def on_node_wait(node_id: str) -> None:
        row = node_execution_rows[node_id]
        row.status = NodeExecutionStatus.waiting
        await _record_event(
            "node_waiting",
            status_value=ExecutionStatus.waiting_approval.value,
            node_id=node_id,
            node_type=row.node_type,
            message=f"Node {node_id} is waiting for approval",
        )
        await db.flush()

    compiled = compile_workflow(
        definition,
        tenant_id=str(tenant_id),
        execution_id=str(execution.id),
        db_session=db,
        on_node_start=on_node_start,
        on_node_complete=on_node_complete,
        on_node_wait=on_node_wait,
        checkpointer=saver,
    )

    initial_state = new_execution_state(
        input_data=execution.input_data,
        execution_id=str(execution.id),
        tenant_id=str(tenant_id),
        user_id=str(execution.created_by) if execution.created_by else "",
        attempt=execution.retry_count,
    )

    timeout_seconds = execution.timeout_seconds or 120
    paused = False
    graph_config = {"configurable": {"thread_id": str(execution.id)}}

    try:
        if is_resume:
            snapshot = await compiled.aget_state(graph_config)
            waiting = any(t.interrupts for t in snapshot.tasks)
            if waiting:
                graph_input: Any = Command(resume=resume_request["value"])
            elif snapshot.next:
                graph_input = None  # crash mid-resume: continue from last checkpoint
            else:
                graph_input = None
        else:
            graph_input = initial_state
        if has_approval:
            # durability="sync": checkpoint writes finish before the next node
            # runs, so they never overlap node use of the shared DB session.
            final_state = await asyncio.wait_for(
                compiled.ainvoke(graph_input, graph_config, durability="sync"), timeout=timeout_seconds
            )
            snapshot = await compiled.aget_state(graph_config)
            paused = any(t.interrupts for t in snapshot.tasks)
            if not paused and graph_input is None and not final_state:
                final_state = snapshot.values
        else:
            final_state = await asyncio.wait_for(
                compiled.ainvoke(initial_state), timeout=timeout_seconds
            )
        if paused:
            _assert_transition(execution.status, ExecutionStatus.waiting_approval)
            execution.status = ExecutionStatus.waiting_approval
            execution.metadata_json = {
                k: v for k, v in (execution.metadata_json or {}).items() if k != "resume"
            }
            await _record_event(
                "execution_waiting_approval",
                status_value=execution.status.value,
                message="Execution paused: waiting for human approval",
            )
            return execution  # committed by the `finally` below
        _assert_transition(execution.status, ExecutionStatus.completed)
        execution.status = ExecutionStatus.completed
        execution.output_data = _to_json_safe(final_state.get("final_output", {}))
        usage = final_state.get("token_usage")
        if isinstance(usage, dict):
            execution.metadata_json = {**(execution.metadata_json or {}), "token_usage": usage}
        await _record_event(
            "execution_completed",
            status_value=execution.status.value,
            message="Execution completed",
            payload={"final_output": execution.output_data},
        )
    except asyncio.TimeoutError:
        _assert_transition(execution.status, ExecutionStatus.failed)
        execution.status = ExecutionStatus.failed
        execution.error_message = f"Execution timed out after {timeout_seconds} seconds"
        execution.metadata_json = {
            **(execution.metadata_json or {}),
            "failure_kind": "timeout",
        }
        await _record_event(
            "execution_failed",
            status_value=execution.status.value,
            message=execution.error_message,
            payload={"failure_kind": "timeout"},
        )
    except ExecutionCancelledError:
        _assert_transition(execution.status, ExecutionStatus.cancelled)
        execution.status = ExecutionStatus.cancelled
        execution.error_message = "Execution cancelled"
        execution.cancelled_at = datetime.now(UTC)
        await _record_event(
            "execution_cancelled",
            status_value=execution.status.value,
            message=execution.error_message,
        )
    except NodeExecutionError as exc:
        _assert_transition(execution.status, ExecutionStatus.failed)
        execution.status = ExecutionStatus.failed
        execution.error_message = str(exc)
        execution.metadata_json = {
            **(execution.metadata_json or {}),
            "failure_kind": "node_error",
        }
        await _record_event(
            "execution_failed",
            status_value=execution.status.value,
            message=execution.error_message,
            payload={"failure_kind": "node_error"},
        )
    except Exception as exc:  # pragma: no cover - defensive
        LOGGER.exception("unexpected error running execution %s", execution.id)
        _assert_transition(execution.status, ExecutionStatus.failed)
        execution.status = ExecutionStatus.failed
        execution.error_message = f"Unexpected execution error: {exc}"
        execution.metadata_json = {
            **(execution.metadata_json or {}),
            "failure_kind": "unexpected_error",
        }
        await _record_event(
            "execution_failed",
            status_value=execution.status.value,
            message=execution.error_message,
            payload={"failure_kind": "unexpected_error"},
        )
    finally:
        if paused:
            # Outside the `except` clauses on purpose: a failure while
            # committing a pause must surface, never be recorded as a
            # (bogus) node failure of a run that did pause correctly.
            await _finish_paused(db, execution)
        else:
            execution.completed_at = datetime.now(UTC)
            execution.last_heartbeat_at = datetime.now(UTC)
            execution.metadata_json = {
                k: v for k, v in (execution.metadata_json or {}).items() if k != "resume"
            }
            if saver is not None and execution.status in (
                ExecutionStatus.completed,
                ExecutionStatus.failed,
                ExecutionStatus.cancelled,
            ):
                await delete_checkpoints(db, execution.id)

            for node in definition.nodes:
                if node.type in TRIGGER_DECLARATION_NODE_TYPES:
                    continue
                if node.id not in node_execution_rows:
                    db.add(
                        NodeExecution(
                            tenant_id=tenant_id,
                            execution_id=execution.id,
                            node_id=node.id,
                            node_type=node.type,
                            status=NodeExecutionStatus.skipped,
                        )
                    )

            await db.flush()
            await db.refresh(execution, attribute_names=["node_executions"])
            await db.commit()

    return execution


async def _finish_paused(db: AsyncSession, execution: WorkflowExecution) -> WorkflowExecution:
    """Commit a paused attempt: checkpoint, approval request, node row and
    `waiting_approval` status land together; the transaction then ends, so
    nothing is held open while waiting for a human."""
    await db.flush()
    await db.refresh(execution, attribute_names=["node_executions"])
    await db.commit()
    return execution


async def execute_workflow(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    workflow_id: uuid.UUID,
    input_data: dict[str, Any],
    max_input_bytes: int,
) -> WorkflowExecution:
    execution = await create_queued_execution(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        workflow_id=workflow_id,
        input_data=input_data,
        max_input_bytes=max_input_bytes,
        max_retries=0,
        timeout_seconds=120,
    )

    return await run_execution_attempt(
        db,
        execution_id=execution.id,
        tenant_id=tenant_id,
        worker_id="inline-executor",
    )
