"""Human-approval lifecycle (Milestone 11).

Concurrency model: every state change takes ``SELECT ... FOR UPDATE`` on
the approval row, so concurrent deciders serialize; the loser sees a
non-pending status and gets 409. A unique partial index additionally
guarantees one decision per user. Pause/resume is driven through the
existing execution row + ARQ queue (see `run_execution_attempt`):

* the node creates the request idempotently and calls LangGraph
  ``interrupt()``; request + checkpoint + ``waiting_approval`` commit
  together and the worker is released;
* a decision flips the execution ``waiting_approval -> queued`` with
  ``metadata.resume`` in the *same transaction* as the decision, then
  (post-commit) enqueues a job with a per-approval job id. If the enqueue
  never happens the execution stays ``queued`` and worker startup
  recovery / the scheduler sweep re-enqueue it.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.authorization import _get_role_name, _role_has_permission
from app.core.config import get_settings
from app.core.database import AdminSessionLocal
from app.core.tenant_context import TenantContext
from app.engine.checkpointer import delete_checkpoints
from app.engine.node_executors.base import NodeExecutionError
from app.engine.state import WorkflowExecutionState
from app.engine.template import render_template, resolve_path
from app.models.approval import (
    ApprovalEvent,
    ApprovalEventType,
    ApprovalRequest,
    ApprovalStatus,
    NotificationOutbox,
)
from app.models.workflow import ExecutionStatus, WorkflowExecution
from app.schemas.workflow import WorkflowNodeDefinition
from app.services.event_registry import APPROVAL_COMPLETED
from app.services.execution_monitoring import mask_sensitive_data, record_execution_event
from app.services.trigger_dispatch import set_tenant_context

LOGGER = logging.getLogger("agentsphere.approvals")


class ApprovalError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class AfterCommit:
    """Side effects to perform once the transaction has committed."""

    tenant_id: uuid.UUID
    approval_id: uuid.UUID
    execution_id: uuid.UUID
    workflow_id: uuid.UUID
    decision: str
    resume_job_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class DecisionOutcome:
    approval: ApprovalRequest
    final: bool
    after_commit: AfterCommit | None = None


# ---------------------------------------------------------------- creation


def _safe_render(template: str | None, state: WorkflowExecutionState, fallback: str) -> str:
    if not template:
        return fallback
    try:
        return render_template(template, state)
    except NodeExecutionError:
        return template  # unresolved placeholders: show the raw text, never fail the run


def build_context(config: dict[str, Any], state: WorkflowExecutionState) -> dict[str, Any]:
    """Approver-facing snapshot: only the paths the workflow author listed,
    masked for secrets and size-limited. The full execution input/outputs
    are never exposed through approvals."""
    max_bytes = get_settings().approval_max_context_bytes
    context: dict[str, Any] = {}
    for path in config.get("contextFields") or []:
        try:
            context[path] = resolve_path(state, path)
        except NodeExecutionError:
            context[path] = None
    context = mask_sensitive_data(context)
    import json

    if len(json.dumps(context, default=str).encode()) > max_bytes:
        return {"_truncated": True, "_note": f"Context exceeded {max_bytes} bytes and was omitted"}
    return json.loads(json.dumps(context, default=str))


async def get_request_for_node(
    db: AsyncSession, execution_id: uuid.UUID, node_id: str, attempt: int
) -> ApprovalRequest | None:
    return (
        await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.execution_id == execution_id,
                ApprovalRequest.node_id == node_id,
                ApprovalRequest.attempt == attempt,
            )
        )
    ).scalar_one_or_none()


def _add_outbox(db: AsyncSession, approval: ApprovalRequest, event_type: str, **payload: Any) -> None:
    db.add(
        NotificationOutbox(
            tenant_id=approval.tenant_id,
            event_type=event_type,
            approval_id=approval.id,
            payload={"title": approval.title, **payload},
        )
    )


def _add_event(
    db: AsyncSession,
    approval: ApprovalRequest,
    event_type: ApprovalEventType,
    *,
    user_id: uuid.UUID | None = None,
    comment: str | None = None,
    data: dict[str, Any] | None = None,
) -> ApprovalEvent:
    event = ApprovalEvent(
        tenant_id=approval.tenant_id,
        approval_id=approval.id,
        event_type=event_type.value,
        user_id=user_id,
        comment=comment,
        data=data or {},
    )
    db.add(event)
    return event


async def create_approval_request(
    db: AsyncSession, *, state: WorkflowExecutionState, node: WorkflowNodeDefinition
) -> ApprovalRequest:
    """Idempotent per (execution, node, attempt): callers check
    `get_request_for_node` first; the unique constraint is the backstop."""
    config = node.config or {}
    execution_id = uuid.UUID(state["execution_id"])
    tenant_id = uuid.UUID(state["tenant_id"])
    execution = (
        await db.execute(
            select(WorkflowExecution).where(
                WorkflowExecution.id == execution_id, WorkflowExecution.tenant_id == tenant_id
            )
        )
    ).scalar_one()

    timeout_hours = config.get("timeoutHours")
    approval = ApprovalRequest(
        tenant_id=tenant_id,
        workflow_id=execution.workflow_id,
        execution_id=execution_id,
        node_id=node.id,
        attempt=int(state.get("attempt") or 0),
        title=_safe_render(config.get("title"), state, node.name or "Approval required")[:255],
        description=_safe_render(config.get("instructions"), state, "") or None,
        context=build_context(config, state),
        requested_by=execution.created_by,
        assigned_user_ids=sorted({str(u) for u in config.get("assigneeUserIds") or []}),
        assigned_roles=sorted({str(r).strip().lower() for r in config.get("approverRoles") or []}),
        required_approvals=int(config.get("requiredApprovals") or 1),
        allow_self_approval=bool(config.get("allowSelfApproval", True)),
        on_expire=config.get("onExpire") or "reject",
        status=ApprovalStatus.pending.value,
        due_at=(
            datetime.now(UTC) + timedelta(hours=float(timeout_hours)) if timeout_hours else None
        ),
    )
    db.add(approval)
    await db.flush()
    _add_event(db, approval, ApprovalEventType.created, user_id=execution.created_by)
    _add_outbox(db, approval, "approval_requested")
    await record_audit_event(
        db,
        action="approval.requested",
        resource_type="approval_request",
        resource_id=str(approval.id),
        tenant_id=tenant_id,
        user_id=execution.created_by,
        metadata={"execution_id": str(execution_id), "node_id": node.id},
    )
    await record_execution_event(
        db,
        tenant_id=tenant_id,
        execution_id=execution_id,
        workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id,
        event_type="approval_requested",
        status=execution.status.value,
        node_id=node.id,
        node_type="human_approval",
        message=f"Approval requested: {approval.title}",
        payload={"approval_id": str(approval.id), "due_at": approval.due_at.isoformat() if approval.due_at else None},
    )
    await db.flush()
    return approval


async def create_tool_approval_request(
    db: AsyncSession,
    *,
    execution_id: uuid.UUID,
    tenant_id: uuid.UUID,
    node_id: str,
    attempt: int,
    title: str,
    description: str,
    context: dict[str, Any],
    approval_config: dict[str, Any],
) -> ApprovalRequest:
    """Approval request bound to one exact agent tool call (Milestone 12).
    `context` carries the tool key, the argument hash and the masked
    arguments; `node_id` is a virtual id `<node>:tool<step>` so several tool
    approvals can exist within one node run. Expiry always rejects."""
    execution = (
        await db.execute(
            select(WorkflowExecution).where(
                WorkflowExecution.id == execution_id, WorkflowExecution.tenant_id == tenant_id
            )
        )
    ).scalar_one()
    cfg = approval_config or {}
    timeout_hours = cfg.get("timeoutHours")
    approval = ApprovalRequest(
        tenant_id=tenant_id,
        workflow_id=execution.workflow_id,
        execution_id=execution_id,
        node_id=node_id[:128],
        attempt=attempt,
        title=title[:255],
        description=description or None,
        context=context,
        requested_by=execution.created_by,
        assigned_user_ids=sorted({str(u) for u in cfg.get("assigneeUserIds") or []}),
        assigned_roles=sorted({str(r).strip().lower() for r in (cfg.get("approverRoles") or ["owner", "admin"])}),
        required_approvals=int(cfg.get("requiredApprovals") or 1),
        allow_self_approval=bool(cfg.get("allowSelfApproval", False)),
        on_expire="reject",
        status=ApprovalStatus.pending.value,
        due_at=(datetime.now(UTC) + timedelta(hours=float(timeout_hours))) if timeout_hours else None,
    )
    db.add(approval)
    await db.flush()
    _add_event(db, approval, ApprovalEventType.created, user_id=execution.created_by)
    _add_outbox(db, approval, "approval_requested")
    await record_audit_event(
        db, action="approval.requested", resource_type="approval_request", resource_id=str(approval.id),
        tenant_id=tenant_id, user_id=execution.created_by,
        metadata={"execution_id": str(execution_id), "node_id": node_id, "kind": "tool_call"},
    )
    await record_execution_event(
        db, tenant_id=tenant_id, execution_id=execution_id, workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id, event_type="approval_requested",
        status=execution.status.value, node_id=node_id, node_type="ai_agent",
        message=f"Approval requested: {approval.title}", payload={"approval_id": str(approval.id)},
    )
    await db.flush()
    return approval


async def get_approval(db: AsyncSession, tenant_id: uuid.UUID, approval_id: uuid.UUID) -> ApprovalRequest | None:
    return (
        await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.id == approval_id, ApprovalRequest.tenant_id == tenant_id
            )
        )
    ).scalar_one_or_none()


# ------------------------------------------------------------ authorization


@dataclass
class Actor:
    user_id: uuid.UUID
    role_name: str | None
    can_decide: bool
    can_manage: bool


async def load_actor(db: AsyncSession, ctx: TenantContext) -> Actor:
    return Actor(
        user_id=ctx.user_id,
        role_name=(await _get_role_name(db, ctx.role_id) or "").lower() or None,
        can_decide=await _role_has_permission(db, ctx.role_id, "approval:decide"),
        can_manage=await _role_has_permission(db, ctx.role_id, "approval:manage"),
    )


def is_assigned(approval: ApprovalRequest, actor: Actor) -> bool:
    users, roles = approval.assigned_user_ids or [], approval.assigned_roles or []
    if not users and not roles:
        return True  # open assignment: anyone holding approval:decide
    return str(actor.user_id) in users or (actor.role_name in roles if actor.role_name else False)


def can_view(approval: ApprovalRequest, actor: Actor) -> bool:
    return actor.can_manage or is_assigned(approval, actor) or approval.requested_by == actor.user_id


def decide_block_reason(approval: ApprovalRequest, actor: Actor) -> str | None:
    if not actor.can_decide:
        return "Missing required permission 'approval:decide'"
    if not is_assigned(approval, actor):
        return "You are not an assigned approver for this request"
    if not approval.allow_self_approval and approval.requested_by == actor.user_id:
        return "Self-approval is not allowed for this request"
    return None


# ------------------------------------------------------------------ helpers


async def _lock_approval(db: AsyncSession, tenant_id: uuid.UUID, approval_id: uuid.UUID) -> ApprovalRequest:
    approval = (
        await db.execute(
            select(ApprovalRequest)
            .where(ApprovalRequest.id == approval_id, ApprovalRequest.tenant_id == tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if approval is None:
        raise ApprovalError("Approval request not found", 404)
    return approval


def _check_comment(comment: str | None) -> str | None:
    comment = (comment or "").strip() or None
    if comment and len(comment) > get_settings().approval_max_comment_chars:
        raise ApprovalError("Comment is too long", 422)
    return comment


async def _prepare_resume(
    db: AsyncSession, approval: ApprovalRequest, value: dict[str, Any]
) -> str | None:
    execution = (
        await db.execute(
            select(WorkflowExecution)
            .where(
                WorkflowExecution.id == approval.execution_id,
                WorkflowExecution.tenant_id == approval.tenant_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if execution is None or execution.status != ExecutionStatus.waiting_approval:
        return None
    job_id = f"wfresume:{approval.id}"
    execution.status = ExecutionStatus.queued
    execution.queue_job_id = job_id
    execution.metadata_json = {
        **(execution.metadata_json or {}),
        "resume": {"approval_id": str(approval.id), "value": value},
    }
    await record_execution_event(
        db,
        tenant_id=approval.tenant_id,
        execution_id=execution.id,
        workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id,
        event_type="approval_decided",
        status=execution.status.value,
        node_id=approval.node_id,
        node_type="human_approval",
        queue_job_id=job_id,
        message=f"Approval {value['decision']}; resume queued",
        payload={"approval_id": str(approval.id), "decision": value["decision"]},
    )
    return job_id


async def _fail_or_cancel_execution(
    db: AsyncSession,
    approval: ApprovalRequest,
    *,
    status: ExecutionStatus,
    message: str,
    event_type: str,
) -> None:
    execution = (
        await db.execute(
            select(WorkflowExecution)
            .where(
                WorkflowExecution.id == approval.execution_id,
                WorkflowExecution.tenant_id == approval.tenant_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if execution is None or execution.status != ExecutionStatus.waiting_approval:
        return
    now = datetime.now(UTC)
    execution.status = status
    execution.completed_at = now
    execution.error_message = message
    if status == ExecutionStatus.cancelled:
        execution.cancelled_at = now
    await delete_checkpoints(db, execution.id)
    await record_execution_event(
        db,
        tenant_id=approval.tenant_id,
        execution_id=execution.id,
        workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id,
        event_type=event_type,
        status=execution.status.value,
        node_id=approval.node_id,
        message=message,
        payload={"approval_id": str(approval.id)},
    )


def _resume_value(approval: ApprovalRequest, decision: str, comment: str | None, by: uuid.UUID | None) -> dict[str, Any]:
    return {
        "decision": decision,
        "approval_id": str(approval.id),
        "comment": comment,
        "decided_by": str(by) if by else None,
        "decided_at": datetime.now(UTC).isoformat(),
    }


# ------------------------------------------------------------------ actions


async def decide(
    db: AsyncSession, ctx: TenantContext, approval_id: uuid.UUID, decision: str, comment: str | None
) -> DecisionOutcome:
    assert decision in ("approve", "reject")
    comment = _check_comment(comment)
    actor = await load_actor(db, ctx)
    approval = await _lock_approval(db, ctx.tenant_id, approval_id)
    if not can_view(approval, actor):
        raise ApprovalError("Approval request not found", 404)
    if approval.status != ApprovalStatus.pending.value:
        raise ApprovalError(f"Approval request is already {approval.status}", 409)
    if approval.due_at and approval.due_at <= datetime.now(UTC):
        raise ApprovalError("Approval request has expired", 409)
    reason = decide_block_reason(approval, actor)
    if reason:
        raise ApprovalError(reason, 403)

    try:
        async with db.begin_nested():
            _add_event(
                db,
                approval,
                ApprovalEventType.approve if decision == "approve" else ApprovalEventType.reject,
                user_id=ctx.user_id,
                comment=comment,
            )
            await db.flush()
    except IntegrityError as exc:
        raise ApprovalError("You have already submitted a decision for this request", 409) from exc

    approvals = int(
        (
            await db.execute(
                select(func.count())
                .select_from(ApprovalEvent)
                .where(
                    ApprovalEvent.approval_id == approval.id,
                    ApprovalEvent.event_type == ApprovalEventType.approve.value,
                )
            )
        ).scalar_one()
    )
    if decision == "approve" and approvals < approval.required_approvals:
        await record_audit_event(
            db, action="approval.vote", resource_type="approval_request",
            resource_id=str(approval.id), tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            metadata={"decision": "approve", "approvals": approvals, "required": approval.required_approvals},
        )
        return DecisionOutcome(approval=approval, final=False)

    final_status = ApprovalStatus.approved if decision == "approve" else ApprovalStatus.rejected
    approval.status = final_status.value
    approval.decided_at = datetime.now(UTC)
    approval.decided_by = ctx.user_id
    approval.decision_comment = comment
    await db.flush()
    await db.refresh(approval)
    outcome_word = "approved" if decision == "approve" else "rejected"
    _add_outbox(
        db, approval, "approval_decided" if decision == "approve" else "approval_rejected",
        decision=outcome_word, decided_by=str(ctx.user_id),
    )
    await record_audit_event(
        db, action=f"approval.{outcome_word}", resource_type="approval_request",
        resource_id=str(approval.id), tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        metadata={"execution_id": str(approval.execution_id), "node_id": approval.node_id},
    )
    job_id = await _prepare_resume(db, approval, _resume_value(approval, outcome_word, comment, ctx.user_id))
    return DecisionOutcome(
        approval=approval,
        final=True,
        after_commit=AfterCommit(
            tenant_id=approval.tenant_id,
            approval_id=approval.id,
            execution_id=approval.execution_id,
            workflow_id=approval.workflow_id,
            decision=outcome_word,
            resume_job_id=job_id,
        ),
    )


async def add_comment(
    db: AsyncSession, ctx: TenantContext, approval_id: uuid.UUID, comment: str
) -> ApprovalEvent:
    comment = _check_comment(comment)
    if not comment:
        raise ApprovalError("Comment must not be empty", 422)
    actor = await load_actor(db, ctx)
    approval = await _lock_approval(db, ctx.tenant_id, approval_id)
    if not can_view(approval, actor):
        raise ApprovalError("Approval request not found", 404)
    event = _add_event(db, approval, ApprovalEventType.comment, user_id=ctx.user_id, comment=comment)
    await record_audit_event(
        db, action="approval.commented", resource_type="approval_request",
        resource_id=str(approval.id), tenant_id=ctx.tenant_id, user_id=ctx.user_id,
    )
    await db.flush()
    return event


async def cancel_approval(
    db: AsyncSession, ctx: TenantContext, approval_id: uuid.UUID, comment: str | None
) -> DecisionOutcome:
    comment = _check_comment(comment)
    actor = await load_actor(db, ctx)
    approval = await _lock_approval(db, ctx.tenant_id, approval_id)
    if not can_view(approval, actor):
        raise ApprovalError("Approval request not found", 404)
    if not (actor.can_manage or approval.requested_by == actor.user_id):
        raise ApprovalError("Only the requester or an approval manager can cancel a request", 403)
    if approval.status != ApprovalStatus.pending.value:
        raise ApprovalError(f"Approval request is already {approval.status}", 409)
    return await _cancel_locked(db, approval, ctx.user_id, comment)


async def _cancel_locked(
    db: AsyncSession, approval: ApprovalRequest, user_id: uuid.UUID | None, comment: str | None
) -> DecisionOutcome:
    approval.status = ApprovalStatus.cancelled.value
    approval.decided_at = datetime.now(UTC)
    approval.decided_by = user_id
    approval.decision_comment = comment
    _add_event(db, approval, ApprovalEventType.cancelled, user_id=user_id, comment=comment)
    _add_outbox(db, approval, "approval_cancelled")
    await record_audit_event(
        db, action="approval.cancelled", resource_type="approval_request",
        resource_id=str(approval.id), tenant_id=approval.tenant_id, user_id=user_id,
        metadata={"execution_id": str(approval.execution_id)},
    )
    await _fail_or_cancel_execution(
        db, approval, status=ExecutionStatus.cancelled,
        message="Execution cancelled: approval request was cancelled", event_type="execution_cancelled",
    )
    await db.flush()
    await db.refresh(approval)
    return DecisionOutcome(
        approval=approval,
        final=True,
        after_commit=AfterCommit(
            approval.tenant_id, approval.id, approval.execution_id, approval.workflow_id, "cancelled"
        ),
    )


async def cancel_stale_approvals(db: AsyncSession, execution: WorkflowExecution) -> None:
    """A fresh attempt re-runs the graph from scratch; requests left over
    from earlier attempts can no longer resume anything."""
    rows = (
        await db.execute(
            select(ApprovalRequest)
            .where(
                ApprovalRequest.execution_id == execution.id,
                ApprovalRequest.status == ApprovalStatus.pending.value,
                ApprovalRequest.attempt != execution.retry_count,
            )
            .with_for_update()
        )
    ).scalars().all()
    for approval in rows:
        approval.status = ApprovalStatus.cancelled.value
        approval.decided_at = datetime.now(UTC)
        approval.decision_comment = "Superseded by a new execution attempt"
        _add_event(db, approval, ApprovalEventType.cancelled, comment=approval.decision_comment)


async def cancel_pending_for_execution(
    db: AsyncSession, execution: WorkflowExecution, user_id: uuid.UUID | None
) -> list[AfterCommit]:
    """Used when the *execution* is cancelled while waiting for approval."""
    rows = (
        await db.execute(
            select(ApprovalRequest)
            .where(
                ApprovalRequest.execution_id == execution.id,
                ApprovalRequest.status == ApprovalStatus.pending.value,
            )
            .with_for_update()
        )
    ).scalars().all()
    out: list[AfterCommit] = []
    for approval in rows:
        outcome = await _cancel_locked(db, approval, user_id, "Execution cancelled")
        if outcome.after_commit:
            out.append(outcome.after_commit)
    return out


# ----------------------------------------------------------- post-commit


async def run_after_commit(items: list[AfterCommit | None]) -> None:
    """Enqueue resume jobs and emit `approval.completed` events. Never
    raises: failures are recovered by queue recovery / stranded sweeps."""
    from app.services.event_dispatch import safe_dispatch_event
    from app.workers.queue import enqueue_workflow_execution_job

    for item in items:
        if item is None:
            continue
        if item.resume_job_id:
            try:
                await enqueue_workflow_execution_job(
                    str(item.execution_id), tenant_id=str(item.tenant_id), job_id=item.resume_job_id
                )
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("approval resume enqueue failed (%s); recovery will retry", type(exc).__name__)
        await safe_dispatch_event(
            tenant_id=item.tenant_id,
            event_type=APPROVAL_COMPLETED,
            event_id=f"{APPROVAL_COMPLETED}:{item.approval_id}",
            source_execution_id=item.execution_id,
            payload={
                "approval_id": str(item.approval_id),
                "decision": item.decision,
                "workflow_id": str(item.workflow_id),
                "execution_id": str(item.execution_id),
            },
        )


# ---------------------------------------------------------------- expiry


async def expire_due(*, now: datetime | None = None, session_factory=None) -> int:
    """Durable expiry (cron-driven, multi-instance safe)."""
    now = now or datetime.now(UTC)
    factory = session_factory or AdminSessionLocal
    count = 0
    for _ in range(get_settings().notification_batch_size):
        after: AfterCommit | None = None
        async with factory() as session:
            approval = (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.status == ApprovalStatus.pending.value,
                        ApprovalRequest.due_at.is_not(None),
                        ApprovalRequest.due_at <= now,
                    )
                    .order_by(ApprovalRequest.due_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if approval is None:
                break
            await set_tenant_context(session, approval.tenant_id)
            approval.status = ApprovalStatus.expired.value
            approval.decided_at = now
            _add_event(session, approval, ApprovalEventType.expired)
            _add_outbox(session, approval, "approval_expired")
            await record_audit_event(
                session, action="approval.expired", resource_type="approval_request",
                resource_id=str(approval.id), tenant_id=approval.tenant_id,
                metadata={"execution_id": str(approval.execution_id), "on_expire": approval.on_expire},
            )
            job_id = None
            if approval.on_expire == "fail":
                await _fail_or_cancel_execution(
                    session, approval, status=ExecutionStatus.failed,
                    message="Approval request expired", event_type="execution_failed",
                )
            else:
                job_id = await _prepare_resume(
                    session, approval, _resume_value(approval, "expired", None, None)
                )
            after = AfterCommit(
                approval.tenant_id, approval.id, approval.execution_id, approval.workflow_id,
                "expired", resume_job_id=job_id,
            )
            await session.commit()
        await run_after_commit([after])
        count += 1
    return count


async def notify_expiring_soon(*, now: datetime | None = None, session_factory=None) -> int:
    now = now or datetime.now(UTC)
    horizon = now + timedelta(seconds=get_settings().approval_expiring_soon_seconds)
    factory = session_factory or AdminSessionLocal
    count = 0
    for _ in range(get_settings().notification_batch_size):
        async with factory() as session:
            approval = (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.status == ApprovalStatus.pending.value,
                        ApprovalRequest.due_at.is_not(None),
                        ApprovalRequest.due_at > now,
                        ApprovalRequest.due_at <= horizon,
                        ApprovalRequest.expiring_notified_at.is_(None),
                    )
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if approval is None:
                break
            await set_tenant_context(session, approval.tenant_id)
            approval.expiring_notified_at = now
            _add_event(session, approval, ApprovalEventType.expiring_soon)
            _add_outbox(session, approval, "approval_expiring", due_at=approval.due_at.isoformat())
            await session.commit()
            count += 1
    return count
