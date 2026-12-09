from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.billing.quota import check_static
from app.core.audit import record_audit_event
from app.core.authorization import require_permission
from app.core.database import get_db
from app.core.tenant_context import TenantContext
from app.models.agent import (
    Agent,
    AgentKnowledgeBase,
    AgentStatus,
    AgentTool,
    AgentVersion,
)
from app.schemas.agent import (
    AgentCreate,
    AgentDetail,
    AgentExecutionRead,
    AgentPublishResponse,
    AgentRead,
    AgentTestRequest,
    AgentTestResponse,
    AgentUpdate,
    AgentVersionCreate,
    AgentVersionRead,
)
from app.services.agent_execution import AgentExecutionError, execute_agent, list_agent_executions

router = APIRouter(prefix="/agents", tags=["agents"])


def _get_draft(versions: list[AgentVersion]) -> AgentVersion:
    draft = [version for version in versions if version.status == AgentStatus.draft]
    if not draft:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Agent has no draft version",
        )
    return max(draft, key=lambda version: version.version_number)


def _build_version(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    version_number: int,
    payload,
) -> AgentVersion:
    version = AgentVersion(
        tenant_id=tenant_id,
        version_number=version_number,
        status=AgentStatus.draft,
        role=payload.role,
        system_prompt=payload.system_prompt,
        model_provider=payload.model_provider,
        model_name=payload.model_name,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        timeout=payload.timeout,
        input_schema=payload.input_schema,
        output_schema=payload.output_schema,
        configuration=payload.configuration,
        created_by=user_id,
    )
    version.tools = [
        AgentTool(
            tenant_id=tenant_id,
            tool_key=tool.tool_key,
            permissions=tool.permissions,
            configuration=tool.configuration,
        )
        for tool in payload.tools
    ]
    version.knowledge_bases = [
        AgentKnowledgeBase(
            tenant_id=tenant_id,
            knowledge_base_id=kb.knowledge_base_id,
            retrieval_configuration=kb.retrieval_configuration,
        )
        for kb in payload.knowledge_bases
    ]
    return version


async def _commit(db: AsyncSession, tenant_ctx: TenantContext) -> None:
    """Commit, then re-apply the tenant context: `set_config(..., true)` is
    transaction-local, so under the RLS-enforced app role every read after a
    commit (refresh, audit insert) is invisible until it is restored."""
    await db.commit()
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :t, true)"),
        {"t": str(tenant_ctx.tenant_id)},
    )


async def _validate_tools(db: AsyncSession, tenant_ctx: TenantContext, version_cfg) -> None:
    from app.services.agent_tools import ToolConfigError, validate_knowledge_bases, validate_tool_configs

    try:
        await validate_tool_configs(
            db, tenant_ctx.tenant_id, tenant_ctx.user_id, version_cfg.tools, tenant_ctx.role_id
        )
        await validate_knowledge_bases(db, tenant_ctx.tenant_id, version_cfg.knowledge_bases)
    except ToolConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _get_owned_agent(
    db: AsyncSession, tenant_id: uuid.UUID, agent_id: uuid.UUID
) -> Agent:
    result = await db.execute(
        select(Agent)
        .options(
            selectinload(Agent.versions).selectinload(AgentVersion.tools),
            selectinload(Agent.versions).selectinload(AgentVersion.knowledge_bases),
        )
        .where(Agent.id == agent_id, Agent.tenant_id == tenant_id)
    )
    agent = result.scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    return agent


@router.post("", response_model=AgentDetail, status_code=status.HTTP_201_CREATED)
async def create_agent(
    payload: AgentCreate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:create")),
) -> AgentDetail:
    agent = Agent(
        tenant_id=tenant_ctx.tenant_id,
        name=payload.name,
        description=payload.description,
        status=AgentStatus.draft,
        created_by=tenant_ctx.user_id,
    )
    await _validate_tools(db, tenant_ctx, payload.version)
    await check_static(db, tenant_ctx.tenant_id, "agents")
    initial = _build_version(
        tenant_ctx.tenant_id, tenant_ctx.user_id, 1, payload.version
    )
    agent.versions.append(initial)
    db.add(agent)
    await db.flush()
    await db.refresh(agent, attribute_names=["versions", "created_at", "updated_at"])
    await _commit(db, tenant_ctx)

    await record_audit_event(
        db,
        tenant_id=tenant_ctx.tenant_id,
        user_id=tenant_ctx.user_id,
        action="agent.created",
        resource_type="agent",
        resource_id=str(agent.id),
        metadata={"name": agent.name},
    )

    return AgentDetail(agent=AgentRead.model_validate(agent), draft=AgentVersionRead.model_validate(initial))


@router.get("", response_model=list[AgentRead])
async def list_agents(
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:read")),
) -> list[AgentRead]:
    result = await db.execute(
        select(Agent)
        .where(Agent.tenant_id == tenant_ctx.tenant_id)
        .order_by(Agent.updated_at.desc())
    )
    return [AgentRead.model_validate(agent) for agent in result.scalars().all()]


@router.get("/{agent_id}", response_model=AgentDetail)
async def get_agent(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:read")),
) -> AgentDetail:
    agent = await _get_owned_agent(db, tenant_ctx.tenant_id, agent_id)
    draft = _get_draft(agent.versions)
    return AgentDetail(agent=AgentRead.model_validate(agent), draft=AgentVersionRead.model_validate(draft))


@router.patch("/{agent_id}", response_model=AgentRead)
async def update_agent(
    agent_id: uuid.UUID,
    payload: AgentUpdate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:update")),
) -> AgentRead:
    agent = await _get_owned_agent(db, tenant_ctx.tenant_id, agent_id)
    if payload.name is not None:
        agent.name = payload.name
    if payload.description is not None:
        agent.description = payload.description
    if payload.status is not None:
        agent.status = payload.status

    await db.flush()
    await db.refresh(agent)
    await _commit(db, tenant_ctx)

    await record_audit_event(
        db,
        tenant_id=tenant_ctx.tenant_id,
        user_id=tenant_ctx.user_id,
        action="agent.updated",
        resource_type="agent",
        resource_id=str(agent.id),
        metadata={"status": agent.status.value},
    )

    return AgentRead.model_validate(agent)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:delete")),
) -> None:
    agent = await _get_owned_agent(db, tenant_ctx.tenant_id, agent_id)
    await db.delete(agent)
    await _commit(db, tenant_ctx)
    await record_audit_event(
        db,
        tenant_id=tenant_ctx.tenant_id,
        user_id=tenant_ctx.user_id,
        action="agent.deleted",
        resource_type="agent",
        resource_id=str(agent_id),
        metadata={},
    )


@router.post("/{agent_id}/versions", response_model=AgentVersionRead, status_code=status.HTTP_201_CREATED)
async def create_agent_version(
    agent_id: uuid.UUID,
    payload: AgentVersionCreate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:update")),
) -> AgentVersionRead:
    agent = await _get_owned_agent(db, tenant_ctx.tenant_id, agent_id)
    next_version_number = max((version.version_number for version in agent.versions), default=0) + 1
    await _validate_tools(db, tenant_ctx, payload.version)
    version = _build_version(
        tenant_ctx.tenant_id,
        tenant_ctx.user_id,
        next_version_number,
        payload.version,
    )
    agent.versions.append(version)
    await db.flush()
    await _commit(db, tenant_ctx)
    await db.refresh(version, attribute_names=["tools", "knowledge_bases"])

    await record_audit_event(
        db,
        tenant_id=tenant_ctx.tenant_id,
        user_id=tenant_ctx.user_id,
        action="agent.version_created",
        resource_type="agent_version",
        resource_id=str(version.id),
        metadata={"agentId": str(agent.id), "version": version.version_number},
    )

    return AgentVersionRead.model_validate(version)


@router.get("/{agent_id}/versions", response_model=list[AgentVersionRead])
async def list_versions(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:read")),
) -> list[AgentVersionRead]:
    agent = await _get_owned_agent(db, tenant_ctx.tenant_id, agent_id)
    ordered = sorted(agent.versions, key=lambda version: version.version_number, reverse=True)
    return [AgentVersionRead.model_validate(version) for version in ordered]


@router.get("/{agent_id}/versions/{version_id}", response_model=AgentVersionRead)
async def get_version(
    agent_id: uuid.UUID,
    version_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:read")),
) -> AgentVersionRead:
    agent = await _get_owned_agent(db, tenant_ctx.tenant_id, agent_id)
    version = next((version for version in agent.versions if version.id == version_id), None)
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent version not found")
    return AgentVersionRead.model_validate(version)


@router.post("/{agent_id}/publish", response_model=AgentPublishResponse)
async def publish_agent(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:publish")),
) -> AgentPublishResponse:
    agent = await _get_owned_agent(db, tenant_ctx.tenant_id, agent_id)
    draft = _get_draft(agent.versions)

    draft.status = AgentStatus.published
    draft.published_at = datetime.now(UTC)
    agent.status = AgentStatus.published
    agent.published_version_number = draft.version_number

    new_draft = AgentVersion(
        tenant_id=tenant_ctx.tenant_id,
        agent_id=agent.id,
        version_number=draft.version_number + 1,
        status=AgentStatus.draft,
        role=draft.role,
        system_prompt=draft.system_prompt,
        model_provider=draft.model_provider,
        model_name=draft.model_name,
        temperature=draft.temperature,
        max_tokens=draft.max_tokens,
        timeout=draft.timeout,
        input_schema=draft.input_schema,
        output_schema=draft.output_schema,
        configuration=draft.configuration,
        created_by=tenant_ctx.user_id,
    )
    new_draft.tools = [
        AgentTool(
            tenant_id=tenant_ctx.tenant_id,
            tool_key=tool.tool_key,
            permissions=tool.permissions,
            configuration=tool.configuration,
        )
        for tool in draft.tools
    ]
    new_draft.knowledge_bases = [
        AgentKnowledgeBase(
            tenant_id=tenant_ctx.tenant_id,
            knowledge_base_id=kb.knowledge_base_id,
            retrieval_configuration=kb.retrieval_configuration,
        )
        for kb in draft.knowledge_bases
    ]
    db.add(new_draft)

    await db.flush()
    await _commit(db, tenant_ctx)
    await db.refresh(draft, attribute_names=["tools", "knowledge_bases"])

    await record_audit_event(
        db,
        tenant_id=tenant_ctx.tenant_id,
        user_id=tenant_ctx.user_id,
        action="agent.published",
        resource_type="agent",
        resource_id=str(agent.id),
        metadata={"version": draft.version_number},
    )

    return AgentPublishResponse(version=AgentVersionRead.model_validate(draft))


@router.post("/{agent_id}/test", response_model=AgentTestResponse)
async def test_agent(
    agent_id: uuid.UUID,
    payload: AgentTestRequest,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:test")),
) -> AgentTestResponse:
    try:
        execution = await execute_agent(
            db,
            tenant_id=tenant_ctx.tenant_id,
            user_id=tenant_ctx.user_id,
            agent_id=agent_id,
            input_payload=payload.input,
            version_number=payload.version_number,
            workflow_execution_id=None,
        )
    except AgentExecutionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    await record_audit_event(
        db,
        tenant_id=tenant_ctx.tenant_id,
        user_id=tenant_ctx.user_id,
        action="agent.tested",
        resource_type="agent",
        resource_id=str(agent_id),
        metadata={"executionId": str(execution.id)},
    )

    return AgentTestResponse(execution=AgentExecutionRead.model_validate(execution))


@router.get("/{agent_id}/executions", response_model=list[AgentExecutionRead])
async def get_agent_executions(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("agent:read")),
) -> list[AgentExecutionRead]:
    await _get_owned_agent(db, tenant_ctx.tenant_id, agent_id)
    executions = await list_agent_executions(db, tenant_id=tenant_ctx.tenant_id, agent_id=agent_id)
    return [AgentExecutionRead.model_validate(execution) for execution in executions]
