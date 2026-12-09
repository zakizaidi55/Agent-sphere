"""Approval inbox + decisions + in-app notifications."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import require_permission
from app.core.database import get_db
from app.core.tenant_context import TenantContext
from app.models.approval import (
    ApprovalEvent,
    ApprovalEventType,
    ApprovalRequest,
    ApprovalStatus,
    Notification,
)
from app.models.identity import User
from app.models.workflow import Workflow, WorkflowExecution
from app.schemas.approval import (
    ApprovalActionResult,
    ApprovalDetail,
    ApprovalEventRead,
    ApprovalList,
    ApprovalSummary,
    CommentRequest,
    DecisionRequest,
    NotificationList,
    NotificationRead,
    UserRef,
)
from app.services import approval_service as svc

router = APIRouter(prefix="/approvals", tags=["approvals"])
notifications_router = APIRouter(prefix="/notifications", tags=["notifications"])


def _http(exc: svc.ApprovalError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _users(db: AsyncSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, UserRef]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = (await db.execute(select(User).where(User.id.in_(wanted)))).scalars().all()
    return {
        u.id: UserRef(
            id=u.id,
            email=u.email,
            name=" ".join(p for p in (u.first_name, u.last_name) if p) or None,
        )
        for u in rows
    }


def _visibility(actor: svc.Actor):
    if actor.can_manage:
        return True
    uid = str(actor.user_id)
    open_ = and_(
        func.jsonb_array_length(ApprovalRequest.assigned_user_ids) == 0,
        func.jsonb_array_length(ApprovalRequest.assigned_roles) == 0,
    )
    clauses = [
        ApprovalRequest.assigned_user_ids.contains([uid]),
        open_,
        ApprovalRequest.requested_by == actor.user_id,
    ]
    if actor.role_name:
        clauses.append(ApprovalRequest.assigned_roles.contains([actor.role_name]))
    return or_(*clauses)


async def _summaries(
    db: AsyncSession, actor: svc.Actor, rows: list[ApprovalRequest]
) -> list[ApprovalSummary]:
    if not rows:
        return []
    ids = [r.id for r in rows]
    counts = dict(
        (
            await db.execute(
                select(ApprovalEvent.approval_id, func.count())
                .where(
                    ApprovalEvent.approval_id.in_(ids),
                    ApprovalEvent.event_type == ApprovalEventType.approve.value,
                )
                .group_by(ApprovalEvent.approval_id)
            )
        ).all()
    )
    mine = {
        r[0]
        for r in (
            await db.execute(
                select(ApprovalEvent.approval_id).where(
                    ApprovalEvent.approval_id.in_(ids),
                    ApprovalEvent.user_id == actor.user_id,
                    ApprovalEvent.event_type.in_(["approve", "reject"]),
                )
            )
        ).all()
    }
    names = {
        r.id: r.name
        for r in (
            await db.execute(select(Workflow.id, Workflow.name).where(Workflow.id.in_({r.workflow_id for r in rows})))
        ).all()
    }
    users = await _users(db, {r.requested_by for r in rows} | {r.decided_by for r in rows})
    out = []
    for r in rows:
        pending = r.status == ApprovalStatus.pending.value
        reason = svc.decide_block_reason(r, actor) if pending else f"Already {r.status}"
        if pending and r.id in mine:
            reason = "You have already voted on this request"
        out.append(
            ApprovalSummary(
                id=r.id,
                workflowId=r.workflow_id,
                workflowName=names.get(r.workflow_id),
                executionId=r.execution_id,
                nodeId=r.node_id,
                title=r.title,
                description=r.description,
                status=r.status,
                requestedBy=users.get(r.requested_by) if r.requested_by else None,
                assignedUserIds=list(r.assigned_user_ids or []),
                assignedRoles=list(r.assigned_roles or []),
                requiredApprovals=r.required_approvals,
                approvalsReceived=int(counts.get(r.id, 0)),
                allowSelfApproval=r.allow_self_approval,
                dueAt=r.due_at,
                createdAt=r.created_at,
                decidedAt=r.decided_at,
                decidedBy=users.get(r.decided_by) if r.decided_by else None,
                decisionComment=r.decision_comment,
                canDecide=pending and reason is None,
                canCancel=pending and (actor.can_manage or r.requested_by == actor.user_id),
                blockedReason=reason,
            )
        )
    return out


@router.get("", response_model=ApprovalList)
async def list_approvals(
    scope: Literal["inbox", "assigned", "group", "history", "all"] = "inbox",
    status_filter: str | None = Query(default=None, alias="status"),
    workflow_id: uuid.UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:read")),
) -> ApprovalList:
    """Scopes: `inbox` = pending requests I can act on (assigned to me, to my
    role, or open); `assigned` = pending, assigned to me by name; `group` =
    pending, assigned to my role; `history` = decided/cancelled/expired I can
    see; `all` = everything I can see."""
    actor = await svc.load_actor(db, ctx)
    uid = str(actor.user_id)
    query = select(ApprovalRequest).where(ApprovalRequest.tenant_id == ctx.tenant_id)
    vis = _visibility(actor)
    if vis is not True:
        query = query.where(vis)
    pending = ApprovalRequest.status == ApprovalStatus.pending.value
    if scope == "inbox":
        open_ = and_(
            func.jsonb_array_length(ApprovalRequest.assigned_user_ids) == 0,
            func.jsonb_array_length(ApprovalRequest.assigned_roles) == 0,
        )
        mine = [ApprovalRequest.assigned_user_ids.contains([uid]), open_]
        if actor.role_name:
            mine.append(ApprovalRequest.assigned_roles.contains([actor.role_name]))
        query = query.where(pending, or_(*mine))
    elif scope == "assigned":
        query = query.where(pending, ApprovalRequest.assigned_user_ids.contains([uid]))
    elif scope == "group":
        if actor.role_name:
            query = query.where(pending, ApprovalRequest.assigned_roles.contains([actor.role_name]))
        else:
            query = query.where(False)
    elif scope == "history":
        query = query.where(ApprovalRequest.status != ApprovalStatus.pending.value)
    if status_filter:
        query = query.where(ApprovalRequest.status == status_filter)
    if workflow_id:
        query = query.where(ApprovalRequest.workflow_id == workflow_id)
    if created_from:
        query = query.where(ApprovalRequest.created_at >= created_from)
    if created_to:
        query = query.where(ApprovalRequest.created_at <= created_to)
    total = int((await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one())
    rows = (
        await db.execute(query.order_by(ApprovalRequest.created_at.desc()).limit(limit).offset(offset))
    ).scalars().all()
    return ApprovalList(items=await _summaries(db, actor, list(rows)), total=total)


async def _detail(db: AsyncSession, actor: svc.Actor, approval: ApprovalRequest) -> ApprovalDetail:
    summary = (await _summaries(db, actor, [approval]))[0]
    events = (
        await db.execute(
            select(ApprovalEvent)
            .where(ApprovalEvent.approval_id == approval.id)
            .order_by(ApprovalEvent.created_at, ApprovalEvent.id)
        )
    ).scalars().all()
    users = await _users(db, {e.user_id for e in events})
    exec_status = (
        await db.execute(
            select(WorkflowExecution.status).where(WorkflowExecution.id == approval.execution_id)
        )
    ).scalar_one_or_none()
    return ApprovalDetail(
        **summary.model_dump(),
        context=approval.context,
        onExpire=approval.on_expire,
        executionStatus=exec_status.value if exec_status else None,
        events=[
            ApprovalEventRead(
                id=e.id,
                eventType=e.event_type,
                user=users.get(e.user_id) if e.user_id else None,
                comment=e.comment,
                data=e.data,
                createdAt=e.created_at,
            )
            for e in events
        ],
    )


async def _get_visible(db: AsyncSession, ctx: TenantContext, approval_id: uuid.UUID):
    actor = await svc.load_actor(db, ctx)
    approval = (
        await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.id == approval_id, ApprovalRequest.tenant_id == ctx.tenant_id
            )
        )
    ).scalar_one_or_none()
    # 404 for other tenants *and* for requests this user may not see.
    if approval is None or not svc.can_view(approval, actor):
        raise HTTPException(status_code=404, detail="Approval request not found")
    return actor, approval


@router.get("/{approval_id}", response_model=ApprovalDetail)
async def get_approval(
    approval_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:read")),
) -> ApprovalDetail:
    actor, approval = await _get_visible(db, ctx, approval_id)
    return await _detail(db, actor, approval)


async def _act(db, ctx, approval_id, runner) -> ApprovalActionResult:
    try:
        outcome = await runner()
    except svc.ApprovalError as exc:
        await db.rollback()
        raise _http(exc) from exc
    actor = await svc.load_actor(db, ctx)
    summary = (await _summaries(db, actor, [outcome.approval]))[0]
    after = outcome.after_commit
    await db.commit()
    await svc.run_after_commit([after])
    return ApprovalActionResult(approval=summary, final=outcome.final)


@router.post("/{approval_id}/approve", response_model=ApprovalActionResult)
async def approve(
    approval_id: uuid.UUID,
    payload: DecisionRequest | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:decide")),
) -> ApprovalActionResult:
    return await _act(
        db, ctx, approval_id,
        lambda: svc.decide(db, ctx, approval_id, "approve", payload.comment if payload else None),
    )


@router.post("/{approval_id}/reject", response_model=ApprovalActionResult)
async def reject(
    approval_id: uuid.UUID,
    payload: DecisionRequest | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:decide")),
) -> ApprovalActionResult:
    return await _act(
        db, ctx, approval_id,
        lambda: svc.decide(db, ctx, approval_id, "reject", payload.comment if payload else None),
    )


@router.post("/{approval_id}/cancel", response_model=ApprovalActionResult)
async def cancel(
    approval_id: uuid.UUID,
    payload: DecisionRequest | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:read")),
) -> ApprovalActionResult:
    """Requester or an approval manager only (checked in the service)."""
    return await _act(
        db, ctx, approval_id,
        lambda: svc.cancel_approval(db, ctx, approval_id, payload.comment if payload else None),
    )


@router.post("/{approval_id}/comments", response_model=ApprovalEventRead, status_code=status.HTTP_201_CREATED)
async def add_comment(
    approval_id: uuid.UUID,
    payload: CommentRequest,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:read")),
) -> ApprovalEventRead:
    try:
        event = await svc.add_comment(db, ctx, approval_id, payload.comment)
    except svc.ApprovalError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await db.refresh(event)
    users = await _users(db, {event.user_id})
    result = ApprovalEventRead(
        id=event.id,
        eventType=event.event_type,
        user=users.get(event.user_id),
        comment=event.comment,
        data=event.data,
        createdAt=event.created_at,
    )
    await db.commit()
    return result


# ------------------------------------------------------------ notifications


@notifications_router.get("", response_model=NotificationList)
async def list_notifications(
    unread_only: bool = False,
    limit: int = Query(default=30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:read")),
) -> NotificationList:
    base = select(Notification).where(
        Notification.tenant_id == ctx.tenant_id, Notification.user_id == ctx.user_id
    )
    unread = int(
        (
            await db.execute(
                select(func.count()).select_from(base.where(Notification.read_at.is_(None)).subquery())
            )
        ).scalar_one()
    )
    if unread_only:
        base = base.where(Notification.read_at.is_(None))
    rows = (await db.execute(base.order_by(Notification.created_at.desc()).limit(limit))).scalars().all()
    return NotificationList(
        unread=unread,
        items=[
            NotificationRead(
                id=n.id, type=n.type, title=n.title, body=n.body, link=n.link,
                data=n.data, readAt=n.read_at, createdAt=n.created_at,
            )
            for n in rows
        ],
    )


@notifications_router.post("/read-all", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_read(
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:read")),
) -> None:
    await db.execute(
        update(Notification)
        .where(
            Notification.tenant_id == ctx.tenant_id,
            Notification.user_id == ctx.user_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=func.now())
    )
    await db.commit()


@notifications_router.post("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_read(
    notification_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("approval:read")),
) -> None:
    result = await db.execute(
        update(Notification)
        .where(
            Notification.id == notification_id,
            Notification.tenant_id == ctx.tenant_id,
            Notification.user_id == ctx.user_id,
        )
        .values(read_at=func.now())
    )
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Notification not found")
    await db.commit()
