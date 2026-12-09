"""Trigger management API (schedules, webhooks, event triggers)."""

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import require_permission
from app.core.database import get_db
from app.core.tenant_context import TenantContext
from app.models.trigger import TriggerRun, WebhookDelivery, WorkflowTrigger
from app.models.workflow import Workflow, WorkflowExecution
from app.schemas.trigger import (
    EventTypeRead,
    RotateSecretRequest,
    SchedulePreviewRequest,
    SchedulePreviewResponse,
    SchedulePreviewRun,
    TriggerCreate,
    TriggerRead,
    TriggerRunRead,
    TriggerUpdate,
    TriggerWithSecret,
    WebhookDeliveryRead,
)
from app.services import trigger_service as svc
from app.services.event_registry import list_event_definitions
from app.services.schedule_calc import ScheduleError, get_zone, preview_runs
from app.services.trigger_config import TriggerConfigError, validate_schedule_config

router = APIRouter(prefix="/triggers", tags=["triggers"])


def _http(exc: svc.TriggerServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _get_trigger(db: AsyncSession, trigger_id: uuid.UUID, tenant_id: uuid.UUID) -> WorkflowTrigger:
    """404 (not 403) for other tenants' triggers: never confirm existence."""
    trigger = (
        await db.execute(
            select(WorkflowTrigger).where(
                WorkflowTrigger.id == trigger_id, WorkflowTrigger.tenant_id == tenant_id
            )
        )
    ).scalar_one_or_none()
    if trigger is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trigger not found")
    return trigger


async def _workflow_names(db: AsyncSession, tenant_id: uuid.UUID) -> dict[uuid.UUID, str]:
    rows = await db.execute(select(Workflow.id, Workflow.name).where(Workflow.tenant_id == tenant_id))
    return {r.id: r.name for r in rows}


# NOTE: static paths are declared before "/{trigger_id}" routes.


@router.get("/event-types", response_model=list[EventTypeRead])
async def list_event_types(
    _ctx: TenantContext = Depends(require_permission("trigger:read")),
) -> list[EventTypeRead]:
    return [
        EventTypeRead(
            type=d.type,
            description=d.description,
            source=d.source,
            filterableFields=sorted(d.filterable_fields),
            payloadSchema=d.json_schema(),
        )
        for d in list_event_definitions()
    ]


@router.post("/schedule-preview", response_model=SchedulePreviewResponse)
async def schedule_preview(
    payload: SchedulePreviewRequest,
    _ctx: TenantContext = Depends(require_permission("trigger:read")),
) -> SchedulePreviewResponse:
    now = datetime.now(UTC)
    try:
        config = validate_schedule_config(payload.config, now=now)
        tz = get_zone(config.get("timezone"))
        runs = preview_runs(config, now=now, count=payload.count, anchor=now)
    except (TriggerConfigError, ScheduleError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return SchedulePreviewResponse(
        timezone=config["timezone"],
        runs=[
            SchedulePreviewRun(utc=r, local=r.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z (UTC%z)"))
            for r in runs
        ],
    )


@router.get("", response_model=list[TriggerRead])
async def list_triggers(
    workflow_id: uuid.UUID | None = None,
    type: Literal["schedule", "webhook", "event"] | None = None,
    state: str | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:read")),
) -> list[TriggerRead]:
    query = select(WorkflowTrigger).where(WorkflowTrigger.tenant_id == ctx.tenant_id)
    if workflow_id:
        query = query.where(WorkflowTrigger.workflow_id == workflow_id)
    if type:
        query = query.where(WorkflowTrigger.trigger_type == type)
    if state:
        query = query.where(WorkflowTrigger.state == state)
    triggers = (await db.execute(query.order_by(WorkflowTrigger.created_at.desc()))).scalars().all()
    names = await _workflow_names(db, ctx.tenant_id)
    return [svc.to_read(t, names.get(t.workflow_id)) for t in triggers]


@router.post("", response_model=TriggerWithSecret, status_code=status.HTTP_201_CREATED)
async def create_trigger(
    payload: TriggerCreate,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:create")),
) -> TriggerWithSecret:
    workflow = (
        await db.execute(
            select(Workflow).where(
                Workflow.id == payload.workflowId, Workflow.tenant_id == ctx.tenant_id
            )
        )
    ).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    try:
        trigger, secret = await svc.create_trigger(
            db,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            workflow_id=workflow.id,
            trigger_type=payload.type,
            name=payload.name,
            config=payload.config,
        )
    except svc.TriggerServiceError as exc:
        raise _http(exc) from exc
    result = svc.to_read_with_secret(trigger, secret, workflow.name)
    await db.commit()
    return result


@router.get("/{trigger_id}", response_model=TriggerRead)
async def get_trigger(
    trigger_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:read")),
) -> TriggerRead:
    trigger = await _get_trigger(db, trigger_id, ctx.tenant_id)
    names = await _workflow_names(db, ctx.tenant_id)
    return svc.to_read(trigger, names.get(trigger.workflow_id))


@router.patch("/{trigger_id}", response_model=TriggerRead)
async def update_trigger(
    trigger_id: uuid.UUID,
    payload: TriggerUpdate,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:update")),
) -> TriggerRead:
    trigger = await _get_trigger(db, trigger_id, ctx.tenant_id)
    try:
        await svc.update_trigger(
            db, trigger, user_id=ctx.user_id, name=payload.name, config=payload.config
        )
    except svc.TriggerServiceError as exc:
        raise _http(exc) from exc
    names = await _workflow_names(db, ctx.tenant_id)
    result = svc.to_read(trigger, names.get(trigger.workflow_id))
    await db.commit()
    return result


@router.post("/{trigger_id}/rotate-secret", response_model=TriggerWithSecret)
async def rotate_trigger_secret(
    trigger_id: uuid.UUID,
    payload: RotateSecretRequest | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:rotate_secret")),
) -> TriggerWithSecret:
    trigger = await _get_trigger(db, trigger_id, ctx.tenant_id)
    try:
        secret = await svc.rotate_secret(
            db,
            trigger,
            user_id=ctx.user_id,
            grace_seconds=payload.graceSeconds if payload else None,
        )
    except svc.TriggerServiceError as exc:
        raise _http(exc) from exc
    names = await _workflow_names(db, ctx.tenant_id)
    result = svc.to_read_with_secret(trigger, secret, names.get(trigger.workflow_id))
    await db.commit()
    return result


@router.post("/{trigger_id}/{action}", response_model=TriggerRead)
async def trigger_action(
    trigger_id: uuid.UUID,
    action: Literal["enable", "disable", "pause", "resume"],
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:update")),
) -> TriggerRead:
    trigger = await _get_trigger(db, trigger_id, ctx.tenant_id)
    try:
        await svc.change_state(db, trigger, action, user_id=ctx.user_id)
    except svc.TriggerServiceError as exc:
        raise _http(exc) from exc
    names = await _workflow_names(db, ctx.tenant_id)
    result = svc.to_read(trigger, names.get(trigger.workflow_id))
    await db.commit()
    return result


@router.delete("/{trigger_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_trigger(
    trigger_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:delete")),
) -> None:
    trigger = await _get_trigger(db, trigger_id, ctx.tenant_id)
    try:
        await svc.delete_trigger(db, trigger, user_id=ctx.user_id)
    except svc.TriggerServiceError as exc:
        raise _http(exc) from exc
    await db.commit()


@router.get("/{trigger_id}/runs", response_model=list[TriggerRunRead])
async def list_trigger_runs(
    trigger_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:read")),
) -> list[TriggerRunRead]:
    await _get_trigger(db, trigger_id, ctx.tenant_id)
    rows = await db.execute(
        select(TriggerRun, WorkflowExecution.status)
        .outerjoin(WorkflowExecution, WorkflowExecution.id == TriggerRun.execution_id)
        .where(TriggerRun.trigger_id == trigger_id, TriggerRun.tenant_id == ctx.tenant_id)
        .order_by(TriggerRun.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return [
        TriggerRunRead(
            id=run.id,
            triggerId=run.trigger_id,
            idempotencyKey=run.idempotency_key,
            scheduledFor=run.scheduled_for,
            status=run.status,
            executionId=run.execution_id,
            executionStatus=exec_status.value if exec_status else None,
            error=run.error,
            detail=run.detail,
            createdAt=run.created_at,
        )
        for run, exec_status in rows.all()
    ]


@router.get("/{trigger_id}/deliveries", response_model=list[WebhookDeliveryRead])
async def list_webhook_deliveries(
    trigger_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("trigger:read")),
) -> list[WebhookDeliveryRead]:
    await _get_trigger(db, trigger_id, ctx.tenant_id)
    rows = (
        await db.execute(
            select(WebhookDelivery)
            .where(
                WebhookDelivery.trigger_id == trigger_id,
                WebhookDelivery.tenant_id == ctx.tenant_id,
            )
            .order_by(WebhookDelivery.received_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return [
        WebhookDeliveryRead(
            id=d.id,
            triggerId=d.trigger_id,
            receivedAt=d.received_at,
            method=d.method,
            outcome=d.outcome,
            statusCode=d.status_code,
            idempotencyKey=d.idempotency_key,
            sourceIp=d.source_ip,
            headers=d.headers,
            bodySize=d.body_size,
            payloadPreview=d.payload_preview,
            executionId=d.execution_id,
            error=d.error,
        )
        for d in rows
    ]
