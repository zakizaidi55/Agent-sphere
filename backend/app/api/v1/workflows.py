import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.billing.quota import check_static, release_reservation
from app.core.audit import record_audit_event
from app.core.config import get_settings
from app.core.database import get_db
from app.core.authorization import require_permission
from app.core.tenant_context import TenantContext
from app.engine.executor import ExecutionError, create_queued_execution
from app.models.workflow import ExecutionStatus
from app.engine.validation import validate_workflow_definition
from app.models.workflow import Workflow, WorkflowStatus, WorkflowVersion
from app.schemas.execution import ExecutionCreate, WorkflowExecutionSummary
from app.services.execution_events_bus import publish_execution_event
from app.services.execution_monitoring import (
    build_execution_event_payload,
    record_execution_event,
)
from app.services.trigger_service import sync_workflow_triggers
from app.workers.queue import enqueue_workflow_execution_job
from app.schemas.workflow import (
    ValidationIssueRead,
    WorkflowCreate,
    WorkflowDefinition,
    WorkflowDefinitionUpdate,
    WorkflowDetail,
    WorkflowDraftUpdate,
    WorkflowMetadataUpdate,
    WorkflowPublishResult,
    WorkflowSummary,
    WorkflowValidationResult,
    WorkflowVersionRead,
    WorkflowVersionSummary,
)

router = APIRouter(prefix="/workflows", tags=["workflows"])


def _empty_definition() -> dict:
    return {"schemaVersion": 1, "nodes": [], "edges": [], "variables": {}}


async def _get_owned_workflow(
    db: AsyncSession, workflow_id: uuid.UUID, tenant_id: uuid.UUID
) -> Workflow:
    """Fetch a workflow scoped to the caller's verified tenant. Returns 404
    (not 403) for cross-tenant access attempts to avoid leaking existence."""
    result = await db.execute(
        select(Workflow)
        .options(selectinload(Workflow.versions))
        .where(Workflow.id == workflow_id, Workflow.tenant_id == tenant_id)
    )
    workflow = result.scalar_one_or_none()
    if workflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found"
        )
    return workflow


def _latest_draft(workflow: Workflow) -> WorkflowVersion:
    draft_versions = [v for v in workflow.versions if v.status == WorkflowStatus.draft]
    if not draft_versions:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Workflow has no draft version",
        )
    return max(draft_versions, key=lambda v: v.version)


def _to_summary(workflow: Workflow) -> WorkflowSummary:
    latest_version = max((v.version for v in workflow.versions), default=0)
    return WorkflowSummary(
        id=workflow.id,
        name=workflow.name,
        description=workflow.description,
        status=workflow.status.value,
        latestVersion=latest_version,
        publishedVersion=workflow.published_version_number,
        createdAt=workflow.created_at,
        updatedAt=workflow.updated_at,
    )


def _to_detail(workflow: Workflow) -> WorkflowDetail:
    draft = _latest_draft(workflow)
    summary = _to_summary(workflow)
    return WorkflowDetail(
        **summary.model_dump(by_alias=False),
        draft=WorkflowVersionRead.model_validate(draft),
    )


@router.get("", response_model=list[WorkflowSummary])
async def list_workflows(
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> list[WorkflowSummary]:
    result = await db.execute(
        select(Workflow)
        .options(selectinload(Workflow.versions))
        .where(Workflow.tenant_id == tenant_ctx.tenant_id)
        .order_by(Workflow.updated_at.desc())
    )
    workflows = result.scalars().all()
    return [_to_summary(w) for w in workflows]


@router.post("", response_model=WorkflowDetail, status_code=status.HTTP_201_CREATED)
async def create_workflow(
    payload: WorkflowCreate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:create")),
) -> WorkflowDetail:
    await check_static(db, tenant_ctx.tenant_id, "workflows")
    workflow = Workflow(
        tenant_id=tenant_ctx.tenant_id,
        name=payload.name,
        description=payload.description,
        status=WorkflowStatus.draft,
        created_by=tenant_ctx.user_id,
    )
    initial_version = WorkflowVersion(
        tenant_id=tenant_ctx.tenant_id,
        version=1,
        status=WorkflowStatus.draft,
        definition=_empty_definition(),
        created_by=tenant_ctx.user_id,
    )
    workflow.versions.append(initial_version)

    db.add(workflow)
    # Flush (not commit) so the transaction -- and the RLS tenant context
    # set via `set_config(..., true)` for it -- stays open while we load
    # the attributes `_to_detail` needs. Committing here first would clear
    # that transaction-local context before the follow-up read, making
    # the just-inserted row invisible to this same RLS-protected session.
    await db.flush()
    await db.refresh(workflow, attribute_names=["versions", "created_at", "updated_at"])
    await db.commit()

    return _to_detail(workflow)


@router.get("/{workflow_id}", response_model=WorkflowDetail)
async def get_workflow(
    workflow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> WorkflowDetail:
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    return _to_detail(workflow)


@router.put("/{workflow_id}/draft", response_model=WorkflowDetail)
async def update_draft(
    workflow_id: uuid.UUID,
    payload: WorkflowDraftUpdate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:update")),
) -> WorkflowDetail:
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    draft = _latest_draft(workflow)

    workflow.name = payload.name
    workflow.description = payload.description
    draft.definition = payload.definition.model_dump(mode="json")

    # Same reasoning as create_workflow: refresh before commit so the RLS
    # tenant context is still active for the read.
    await db.flush()
    await db.refresh(workflow, attribute_names=["versions", "updated_at"])
    await db.commit()

    return _to_detail(workflow)


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workflow(
    workflow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:delete")),
) -> None:
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    await db.delete(workflow)
    await db.commit()


@router.post("/{workflow_id}/archive", response_model=WorkflowDetail)
async def archive_workflow(
    workflow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:update")),
) -> WorkflowDetail:
    """Hides the workflow and blocks new executions (they require status `published`). Nothing is deleted;
    history, versions and triggers stay intact and `unarchive` restores the previous state."""
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    if workflow.status == WorkflowStatus.archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Workflow is already archived")
    workflow.status = WorkflowStatus.archived
    await record_audit_event(db, action="workflow.archived", resource_type="workflow", resource_id=str(workflow.id),
                             tenant_id=tenant_ctx.tenant_id, user_id=tenant_ctx.user_id)
    await db.flush()
    await db.refresh(workflow, attribute_names=["versions", "updated_at"])
    await db.commit()
    return _to_detail(workflow)


@router.post("/{workflow_id}/unarchive", response_model=WorkflowDetail)
async def unarchive_workflow(
    workflow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:update")),
) -> WorkflowDetail:
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    if workflow.status != WorkflowStatus.archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Workflow is not archived")
    workflow.status = (WorkflowStatus.published if workflow.published_version_number is not None
                       else WorkflowStatus.draft)
    await record_audit_event(db, action="workflow.unarchived", resource_type="workflow", resource_id=str(workflow.id),
                             tenant_id=tenant_ctx.tenant_id, user_id=tenant_ctx.user_id)
    await db.flush()
    await db.refresh(workflow, attribute_names=["versions", "updated_at"])
    await db.commit()
    return _to_detail(workflow)


@router.put("/{workflow_id}", response_model=WorkflowDetail)
async def update_workflow_metadata(
    workflow_id: uuid.UUID,
    payload: WorkflowMetadataUpdate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:update")),
) -> WorkflowDetail:
    """Updates workflow-level metadata (name/description) only, without
    touching the draft definition. See `update_draft` /
    `update_workflow_definition` for the definition itself."""
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)

    workflow.name = payload.name
    workflow.description = payload.description

    await db.flush()
    await db.refresh(workflow, attribute_names=["versions", "updated_at"])
    await db.commit()

    return _to_detail(workflow)


@router.put("/{workflow_id}/definition", response_model=WorkflowDetail)
async def update_workflow_definition(
    workflow_id: uuid.UUID,
    payload: WorkflowDefinitionUpdate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:update")),
) -> WorkflowDetail:
    """Updates only the draft definition. Published versions are
    immutable -- this always targets the current (status=draft) version,
    never a published one."""
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    draft = _latest_draft(workflow)

    draft.definition = payload.definition.model_dump(mode="json")

    await db.flush()
    await db.refresh(workflow, attribute_names=["versions"])
    await db.commit()

    return _to_detail(workflow)


@router.post("/{workflow_id}/validate", response_model=WorkflowValidationResult)
async def validate_workflow(
    workflow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> WorkflowValidationResult:
    """Validates the current draft definition's structure. Does not
    require every node type to be executable yet -- a work-in-progress
    draft may reference node types without a registered executor
    (`api_request`, `human_approval`); that's only enforced at
    publish/execute time."""
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    draft = _latest_draft(workflow)

    definition = WorkflowDefinition.model_validate(draft.definition)
    result = validate_workflow_definition(definition, require_executable=False)

    return WorkflowValidationResult(
        valid=result.valid,
        errors=[
            ValidationIssueRead(code=e.code, message=e.message, nodeId=e.node_id)
            for e in result.errors
        ],
    )


@router.post("/{workflow_id}/publish", response_model=WorkflowPublishResult)
async def publish_workflow(
    workflow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:publish")),
) -> WorkflowPublishResult:
    """Publishes the current draft as a new, immutable version, then
    opens a fresh draft (copied from what was just published) so editing
    can continue without ever mutating a published version in place."""
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    draft = _latest_draft(workflow)

    definition = WorkflowDefinition.model_validate(draft.definition)
    result = validate_workflow_definition(definition, require_executable=True)
    if not result.valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "message": "Workflow definition failed validation",
                "errors": [e.to_dict() for e in result.errors],
            },
        )

    now = datetime.now(UTC)
    draft.status = WorkflowStatus.published
    draft.published_at = now

    workflow.status = WorkflowStatus.published
    workflow.published_version_number = draft.version

    new_draft = WorkflowVersion(
        tenant_id=tenant_ctx.tenant_id,
        workflow_id=workflow.id,
        version=draft.version + 1,
        status=WorkflowStatus.draft,
        definition=draft.definition,
        created_by=tenant_ctx.user_id,
    )
    db.add(new_draft)

    # Reconcile schedule/webhook trigger declarations with this version.
    await sync_workflow_triggers(
        db,
        tenant_id=tenant_ctx.tenant_id,
        user_id=tenant_ctx.user_id,
        workflow_id=workflow.id,
        definition=definition,
    )

    await db.flush()
    await db.commit()

    return WorkflowPublishResult.model_validate(draft)


@router.get("/{workflow_id}/versions", response_model=list[WorkflowVersionSummary])
async def list_workflow_versions(
    workflow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:read")),
) -> list[WorkflowVersionSummary]:
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    ordered = sorted(workflow.versions, key=lambda v: v.version, reverse=True)
    return [WorkflowVersionSummary.model_validate(v) for v in ordered]


@router.post("/{workflow_id}/versions/{version_number}/restore", response_model=WorkflowDetail)
async def restore_workflow_version(
    workflow_id: uuid.UUID,
    version_number: int,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:update")),
) -> WorkflowDetail:
    """Copies a historical version definition into the current draft.

    Historical versions remain immutable. Restore is implemented as a
    draft overwrite so users can continue editing and re-publish.
    """
    workflow = await _get_owned_workflow(db, workflow_id, tenant_ctx.tenant_id)
    source = next((v for v in workflow.versions if v.version == version_number), None)
    if source is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workflow version not found",
        )

    draft = _latest_draft(workflow)
    draft.definition = source.definition

    await db.flush()
    await db.refresh(workflow, attribute_names=["versions", "updated_at"])
    await db.commit()

    return _to_detail(workflow)


@router.post(
    "/{workflow_id}/execute",
    response_model=WorkflowExecutionSummary,
    status_code=status.HTTP_201_CREATED,
)
async def execute_workflow_endpoint(
    workflow_id: uuid.UUID,
    payload: ExecutionCreate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("workflow:execute")),
) -> WorkflowExecutionSummary:
    """Enqueues asynchronous execution of the latest published workflow."""
    settings = get_settings()
    try:
        execution = await create_queued_execution(
            db,
            tenant_id=tenant_ctx.tenant_id,
            user_id=tenant_ctx.user_id,
            workflow_id=workflow_id,
            input_data=payload.input_data,
            max_input_bytes=settings.workflow_execution_max_input_bytes,
            max_retries=settings.workflow_retry_max_attempts,
            timeout_seconds=payload.timeout_seconds
            or settings.workflow_execution_timeout_seconds,
            idempotency_key=payload.idempotency_key,
        )
    except ExecutionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    queued_event = await record_execution_event(
        db,
        tenant_id=tenant_ctx.tenant_id,
        execution_id=execution.id,
        workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id,
        event_type="execution_queued",
        status=execution.status.value,
        retry_count=execution.retry_count,
        queue_job_id=execution.queue_job_id,
        message="Execution queued",
    )
    await db.commit()
    await publish_execution_event(
        str(tenant_ctx.tenant_id),
        build_execution_event_payload(queued_event),
    )

    try:
        await enqueue_workflow_execution_job(
            str(execution.id),
            tenant_id=str(tenant_ctx.tenant_id),
            job_id=execution.queue_job_id or f"wfexec:{execution.id}",
        )
    except Exception as exc:
        execution.status = ExecutionStatus.failed
        execution.error_message = f"Failed to enqueue execution job: {exc}"
        await release_reservation(db, tenant_ctx.tenant_id, f"wfexec:{execution.id}")  # never started: not billed
        failed_event = await record_execution_event(
            db,
            tenant_id=tenant_ctx.tenant_id,
            execution_id=execution.id,
            workflow_id=execution.workflow_id,
            workflow_version_id=execution.workflow_version_id,
            event_type="execution_enqueue_failed",
            status=execution.status.value,
            retry_count=execution.retry_count,
            queue_job_id=execution.queue_job_id,
            message="Failed to enqueue execution",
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
            detail="Unable to enqueue workflow execution",
        ) from exc

    return WorkflowExecutionSummary.model_validate(execution)
