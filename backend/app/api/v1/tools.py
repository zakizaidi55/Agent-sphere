"""Tool catalog, direct tool test runs and tool execution history."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.authorization import require_permission
from app.core.database import get_db
from app.core.tenant_context import TenantContext
from app.models.integration import ToolExecution
from app.services.tool_runtime import AgentToolBinding, CallContext, execute_tool_call
from app.tools.registry import get_tool, list_tools, public_description

router = APIRouter(prefix="/tools", tags=["tools"])
executions_router = APIRouter(prefix="/tool-executions", tags=["tools"])


@router.get("")
async def list_catalog(
    category: str | None = None,
    provider: str | None = None,
    tenant_ctx: TenantContext = Depends(require_permission("tool:read")),
) -> dict[str, Any]:
    tools = list_tools(category=category, provider=provider)
    return {
        "tools": [public_description(t) for t in tools],
        "categories": sorted({t.category for t in list_tools()}),
    }


@router.get("/{tool_key}")
async def get_tool_detail(
    tool_key: str, tenant_ctx: TenantContext = Depends(require_permission("tool:read"))
) -> dict[str, Any]:
    spec = get_tool(tool_key)
    if spec is None:
        raise HTTPException(status_code=404, detail="Tool not found")
    return public_description(spec)


class ToolTestRequest(BaseModel):
    connectionId: uuid.UUID | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)
    access: Literal["read_only", "read_write"] = "read_only"


@router.post("/{tool_key}/test")
async def test_tool(
    tool_key: str,
    payload: ToolTestRequest,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("tool:manage")),
) -> dict[str, Any]:
    """Run one tool directly (admin diagnostics). Goes through the same
    runtime as agents; approval-gated actions are denied here (no workflow to
    pause), and write calls still need ``access: read_write``."""
    if get_tool(tool_key) is None:
        raise HTTPException(status_code=404, detail="Tool not found")
    binding = AgentToolBinding(
        tool_key=tool_key, access=payload.access, connection_id=payload.connectionId,
        settings=payload.settings, approval={"mode": "never"},
    )
    cc = CallContext(
        tenant_id=tenant_ctx.tenant_id, user_id=tenant_ctx.user_id, agent_id=None,
        agent_execution_id=None, workflow_execution_id=None, node_id=None, attempt=0,
        bindings={tool_key: binding}, can_pause=False,
    )
    outcome = await execute_tool_call(db, cc, tool_key, payload.arguments, 0)
    await record_audit_event(
        db, action="tool.test_run", resource_type="tool", resource_id=tool_key,
        tenant_id=tenant_ctx.tenant_id, user_id=tenant_ctx.user_id,
        metadata={"status": outcome.status, "error_code": outcome.error_code},
    )
    await db.commit()
    return {"status": outcome.status, "toolExecutionId": outcome.tool_execution_id, **outcome.content}


def _read(te: ToolExecution) -> dict[str, Any]:
    out_meta = {k: v for k, v in (te.output_meta or {}).items() if k != "result"}
    return {
        "id": te.id, "toolKey": te.tool_key, "toolVersion": te.tool_version, "status": te.status,
        "agentId": te.agent_id, "agentExecutionId": te.agent_execution_id,
        "workflowExecutionId": te.workflow_execution_id, "nodeId": te.node_id, "stepIndex": te.step_index,
        "connectionId": te.connection_id, "userId": te.user_id, "approvalId": te.approval_id,
        "inputMeta": te.input_meta, "outputMeta": out_meta, "errorCode": te.error_code, "error": te.error,
        "attempts": te.attempts, "startedAt": te.started_at, "completedAt": te.completed_at,
        "durationMs": te.duration_ms, "createdAt": te.created_at,
    }


@executions_router.get("")
async def list_tool_executions(
    toolKey: str | None = None,
    status_: str | None = Query(default=None, alias="status"),
    workflowExecutionId: uuid.UUID | None = None,
    agentExecutionId: uuid.UUID | None = None,
    agentId: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("tool:read")),
) -> dict[str, Any]:
    conds = [ToolExecution.tenant_id == tenant_ctx.tenant_id]
    if toolKey:
        conds.append(ToolExecution.tool_key == toolKey)
    if status_:
        conds.append(ToolExecution.status == status_)
    if workflowExecutionId:
        conds.append(ToolExecution.workflow_execution_id == workflowExecutionId)
    if agentExecutionId:
        conds.append(ToolExecution.agent_execution_id == agentExecutionId)
    if agentId:
        conds.append(ToolExecution.agent_id == agentId)
    total = (await db.execute(select(func.count()).select_from(ToolExecution).where(*conds))).scalar_one()
    rows = (await db.execute(select(ToolExecution).where(*conds).order_by(
        ToolExecution.created_at.desc()).limit(limit).offset(offset))).scalars().all()
    return {"items": [_read(r) for r in rows], "total": total}


@executions_router.get("/{execution_id}")
async def get_tool_execution(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("tool:read")),
) -> dict[str, Any]:
    te = (await db.execute(select(ToolExecution).where(
        ToolExecution.id == execution_id, ToolExecution.tenant_id == tenant_ctx.tenant_id))).scalar_one_or_none()
    if te is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool execution not found")
    return _read(te)
