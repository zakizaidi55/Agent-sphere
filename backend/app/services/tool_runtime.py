"""Tool execution runtime (Milestone 12).

Every tool call — from an agent loop or the admin test endpoint — goes
through :func:`execute_tool_call`, which enforces, in order:

1. registry lookup + availability
2. the agent actually has the tool enabled (never trust the LLM's choice)
3. argument validation against the tool's JSON schema
4. invoking-user permissions (re-checked here, not just in the UI)
5. read-only vs read/write access and per-run / per-tenant limits
6. configurable human-approval policy, bound to the exact arguments
7. connection authorization (tenant, provider, status, ownership)
8. execution with timeout + (read-only) retries
9. durable, sanitised history (``tool_executions``) + M9 execution events
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.billing import quota
from app.billing.errors import QuotaError
from app.core.config import get_settings
from app.core.webhook_rate_limit import hit as rate_limit_hit
from app.models.identity import Membership, MembershipStatus, Permission, RolePermission
from app.models.integration import ToolExecution
from app.models.workflow import WorkflowExecution
from app.services import connections as conn_service
from app.services.execution_monitoring import mask_sensitive_data, record_execution_event
from app.tools.base import RISK_READ, ToolContext, ToolError, ToolSpec
from app.tools.net import SafeHttpClient
from app.tools.registry import get_tool, validate_args, validate_output

LOGGER = logging.getLogger("agentsphere.tools")
TERMINAL = {"succeeded", "failed", "denied", "rejected", "timeout"}


@dataclass
class AgentToolBinding:
    tool_key: str
    access: str = "read_only"  # read_only | read_write
    connection_id: uuid.UUID | None = None
    settings: dict[str, Any] = field(default_factory=dict)
    approval: dict[str, Any] = field(default_factory=dict)
    limits: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True


def binding_from_row(row) -> AgentToolBinding:
    cfg = row.configuration or {}
    conn = cfg.get("connectionId")
    try:
        conn_id = uuid.UUID(conn) if conn else None
    except ValueError:
        conn_id = None
    return AgentToolBinding(
        tool_key=row.tool_key or "",
        access="read_write" if "write" in (row.permissions or []) else "read_only",
        connection_id=conn_id,
        settings=cfg.get("settings") or {},
        approval=cfg.get("approval") or {},
        limits=cfg.get("limits") or {},
        enabled=cfg.get("enabled", True) is not False,
    )


@dataclass
class CallContext:
    tenant_id: uuid.UUID
    user_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    agent_execution_id: uuid.UUID | None
    workflow_execution_id: uuid.UUID | None
    node_id: str | None
    attempt: int
    bindings: dict[str, AgentToolBinding]
    #: when False (test runs / direct calls) approval-gated calls are denied
    can_pause: bool = False


@dataclass
class ToolOutcome:
    status: str  # succeeded | error | pending_approval
    content: dict[str, Any]
    tool_execution_id: uuid.UUID | None = None
    approval_id: uuid.UUID | None = None
    error_code: str | None = None


# ------------------------------------------------------------------ helpers


def args_hash(tool_key: str, args: dict[str, Any], connection_id: uuid.UUID | None) -> str:
    canonical = json.dumps(
        {"tool": tool_key, "args": args, "connection": str(connection_id) if connection_id else None},
        sort_keys=True, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def sanitize_for_history(value: Any, depth: int = 0) -> Any:
    """Masks secret-looking keys and replaces long strings by a length marker
    so message bodies / documents never land in history."""
    value = mask_sensitive_data(value)
    if isinstance(value, dict):
        return {k: sanitize_for_history(v, depth + 1) for k, v in list(value.items())[:30]}
    if isinstance(value, list):
        return [sanitize_for_history(v, depth + 1) for v in value[:20]]
    if isinstance(value, str) and len(value) > 120:
        return f"{value[:60]}…[{len(value)} chars]"
    return value


def summarize_output(data: Any, truncated: bool) -> dict[str, Any]:
    raw = json.dumps(data, default=str)
    meta: dict[str, Any] = {"bytes": len(raw.encode()), "truncated": truncated}
    if isinstance(data, dict):
        meta["keys"] = sorted(data.keys())[:20]
        for k, v in data.items():
            if isinstance(v, list):
                meta.setdefault("counts", {})[k] = len(v)
    return meta


async def user_has_permissions(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, perms: list[str]) -> bool:
    membership = (await db.execute(select(Membership).where(
        Membership.tenant_id == tenant_id, Membership.user_id == user_id,
        Membership.status == MembershipStatus.active))).scalar_one_or_none()
    if membership is None:
        return False
    names = set((await db.execute(
        select(Permission.name).join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == membership.role_id))).scalars())
    return all(p in names for p in perms)


async def _commit(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    await db.commit()
    await db.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant_id)})


async def _emit(db: AsyncSession, cc: CallContext, event_type: str, te: ToolExecution, message: str) -> None:
    if cc.workflow_execution_id is None:
        return
    try:
        execution = (await db.execute(select(WorkflowExecution).where(
            WorkflowExecution.id == cc.workflow_execution_id,
            WorkflowExecution.tenant_id == cc.tenant_id))).scalar_one_or_none()
        if execution is None:
            return
        await record_execution_event(
            db, tenant_id=cc.tenant_id, execution_id=execution.id, workflow_id=execution.workflow_id,
            workflow_version_id=execution.workflow_version_id, event_type=event_type, status=te.status,
            node_id=cc.node_id, node_type="ai_agent", message=message[:500],
            payload={"tool_execution_id": str(te.id), "tool": te.tool_key, "tool_version": te.tool_version,
                     "duration_ms": te.duration_ms, "error_code": te.error_code},
        )
    except Exception:  # noqa: BLE001 - monitoring must never break execution
        LOGGER.warning("tool event recording failed", exc_info=True)


def _err(code: str, message: str, te: ToolExecution | None = None) -> ToolOutcome:
    return ToolOutcome("error", {"error": {"code": code, "message": message}},
                       tool_execution_id=te.id if te else None, error_code=code)


async def _finish(db, cc, te: ToolExecution, status: str, *, code: str | None = None, message: str | None = None,
                  started: float | None = None, event: str = "tool_call_failed") -> None:
    te.status = status
    te.error_code = code
    te.error = (message or None) and message[:1000]
    te.completed_at = datetime.now(UTC)
    if started is not None:
        te.duration_ms = int((perf_counter() - started) * 1000)
    await db.flush()
    await _emit(db, cc, event, te, f"{te.tool_key}: {status}" + (f" ({code})" if code else ""))
    await _commit(db, cc.tenant_id)


# --------------------------------------------------------------------- main


async def execute_tool_call(
    db: AsyncSession, cc: CallContext, tool_key: str, args: Any, step_index: int,
    *, client: SafeHttpClient | None = None,
) -> ToolOutcome:
    settings = get_settings()
    spec = get_tool(tool_key)
    call_key = f"{cc.agent_execution_id}:{step_index}" if cc.agent_execution_id else None

    te: ToolExecution | None = None
    if call_key:
        te = (await db.execute(select(ToolExecution).where(
            ToolExecution.tenant_id == cc.tenant_id, ToolExecution.call_key == call_key))).scalar_one_or_none()

    binding = cc.bindings.get(tool_key)
    safe_args = args if isinstance(args, dict) else {}

    def new_row(status: str) -> ToolExecution:
        return ToolExecution(
            tenant_id=cc.tenant_id, tool_key=tool_key, tool_version=spec.version if spec else "0",
            call_key=call_key, agent_id=cc.agent_id, agent_execution_id=cc.agent_execution_id,
            workflow_execution_id=cc.workflow_execution_id, node_id=cc.node_id, step_index=step_index,
            connection_id=binding.connection_id if binding else None, user_id=cc.user_id, status=status,
            input_meta=sanitize_for_history(safe_args), started_at=datetime.now(UTC), attempts=0,
            args_hash=args_hash(tool_key, safe_args, binding.connection_id if binding else None),
        )

    async def deny(code: str, message: str) -> ToolOutcome:
        nonlocal te
        if te is None:
            te = new_row("denied")
            db.add(te)
            await db.flush()
        await _finish(db, cc, te, "denied", code=code, message=message, event="tool_call_denied")
        return _err(code, message, te)

    # 1-2. registry + agent enablement
    if spec is None:
        return await deny("unknown_tool", f"Tool '{tool_key}' does not exist")
    if spec.availability()["status"] == "unavailable":
        return await deny("tool_unavailable", spec.availability()["reason"] or "Tool unavailable")
    if binding is None or not binding.enabled:
        return await deny("tool_not_enabled", f"Tool '{tool_key}' is not enabled for this agent")

    # Replay protection: a finished call is never executed twice.
    if te is not None and te.status == "succeeded":
        return ToolOutcome("succeeded", {"result": te.output_meta.get("result")}, te.id)
    if te is not None and te.status in {"denied", "failed", "rejected", "timeout"}:
        return _err(te.error_code or te.status, te.error or "Tool call failed earlier", te)
    if te is not None and te.status == "running" and spec.risk_of(safe_args) != RISK_READ:
        # A write may or may not have happened before a crash: never repeat it.
        te_ = te
        await _finish(db, cc, te_, "failed", code="outcome_unknown",
                      message="The call was interrupted; its outcome is unknown and it was not repeated")
        return _err("outcome_unknown", te_.error or "", te_)

    # 3. argument validation
    errors = validate_args(spec, args)
    if errors:
        if te is None:
            te = new_row("failed")
            db.add(te)
            await db.flush()
        await _finish(db, cc, te, "failed", code="invalid_arguments", message="; ".join(errors))
        return _err("invalid_arguments", "; ".join(errors), te)

    # 4. invoking-user permissions (re-checked at execution time)
    if cc.user_id is not None:
        needed = ["tool:execute", *spec.required_permissions]
        if not await user_has_permissions(db, cc.tenant_id, cc.user_id, needed):
            return await deny("permission_denied", "The invoking user lacks permission to use tools")

    # 5. access level + limits
    risk = spec.risk_of(safe_args)
    if risk != RISK_READ and binding.access != "read_write":
        return await deny("write_not_permitted", "This agent only has read-only access to this tool")
    max_calls = min(int(binding.limits.get("maxCalls") or settings.tool_max_calls_per_agent_run),
                    settings.tool_hard_max_calls_per_agent_run)
    if cc.agent_execution_id and te is None:
        used = (await db.execute(select(func.count()).select_from(ToolExecution).where(
            ToolExecution.tenant_id == cc.tenant_id,
            ToolExecution.agent_execution_id == cc.agent_execution_id))).scalar_one()
        if used >= max_calls:
            return await deny("call_limit_reached", f"Tool call limit of {max_calls} reached for this run")
    allowed, _ = await rate_limit_hit(f"tools:{cc.tenant_id}", settings.tool_rate_limit_per_minute)
    if not allowed:
        return await deny("rate_limited", "Tool usage rate limit reached; try again shortly")

    # 6. approval policy (bound to exact args + connection)
    bound_hash = args_hash(tool_key, args, binding.connection_id)
    reason = _approval_reason(spec, binding, safe_args, risk)
    if reason:
        if not (cc.can_pause and cc.workflow_execution_id and cc.node_id):
            return await deny("approval_unavailable",
                              f"This action requires human approval ({reason}), which is only available in workflow runs")
        outcome = await _approval_gate(db, cc, spec, binding, te, new_row, safe_args, bound_hash, reason)
        if isinstance(outcome, ToolOutcome):
            return outcome
        te = outcome  # approved row, ready to execute
    if te is None:
        te = new_row("running")
        db.add(te)
        try:
            await db.flush()
        except IntegrityError:  # concurrent duplicate delivery of the same call
            await db.rollback()
            await db.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(cc.tenant_id)})
            return _err("duplicate_call", "This tool call is already being processed")
    if te.args_hash != bound_hash:
        return await deny("arguments_changed", "Arguments differ from what was approved")

    # 6b. plan enforcement: integration availability on the plan, then the monthly tool-call allowance
    try:
        if spec.provider:
            await quota.ensure_provider_allowed(db, cc.tenant_id, spec.provider)
    except QuotaError as exc:
        await _finish(db, cc, te, "denied", code=exc.code, message=exc.message, event="tool_call_denied")
        return ToolOutcome("error", {"error": {"code": exc.code, "message": exc.message, **exc.extra}},
                           tool_execution_id=te.id, error_code=exc.code)

    # 7. connection authorization
    credentials: dict[str, Any] | None = None
    connection_config: dict[str, Any] = {}
    if spec.provider:
        try:
            if binding.connection_id is None:
                raise ToolError("connection_required", f"Tool '{tool_key}' needs a connection configured on the agent")
            conn = await conn_service.get_connection(db, cc.tenant_id, binding.connection_id)
            conn = conn_service.assert_usable(conn, tenant_id=cc.tenant_id, user_id=cc.user_id, provider=spec.provider)
            credentials = await conn_service.credentials_for_use(db, conn)
            connection_config = dict(conn.config or {})
            te.connection_id = conn.id
        except ToolError as exc:
            await _finish(db, cc, te, "denied", code=exc.code, message=exc.message, event="tool_call_denied")
            return _err(exc.code, exc.message, te)

    # 8. execute
    try:
        await quota.consume(db, cc.tenant_id, "tool_calls", 1, key=f"toolcall:{te.id}", resource_id=str(te.id),
                            execution_id=cc.workflow_execution_id, user_id=cc.user_id,
                            metadata={"tool": tool_key, "version": spec.version})
    except QuotaError as exc:
        await _finish(db, cc, te, "denied", code=exc.code, message=exc.message, event="tool_call_denied")
        return ToolOutcome("error", {"error": {"code": exc.code, "message": exc.message, **exc.extra}},
                           tool_execution_id=te.id, error_code=exc.code)
    timeout = min(float(binding.limits.get("timeoutSeconds") or spec.timeout_seconds), settings.tool_max_timeout_seconds)
    te.status = "running"
    te.started_at = datetime.now(UTC)
    await db.flush()
    await _emit(db, cc, "tool_call_started", te, f"{tool_key} started")
    await _commit(db, cc.tenant_id)

    ctx = ToolContext(
        tenant_id=cc.tenant_id, user_id=cc.user_id, agent_id=cc.agent_id, settings=binding.settings,
        credentials=credentials, connection_config=connection_config, http=client or SafeHttpClient(),
        timeout_seconds=timeout, db=db,
        correlation={"agent_execution_id": str(cc.agent_execution_id) if cc.agent_execution_id else None,
                     "workflow_execution_id": str(cc.workflow_execution_id) if cc.workflow_execution_id else None},
    )
    started = perf_counter()
    max_attempts = spec.retry.max_attempts if risk == RISK_READ else 1
    last_error: ToolError | None = None
    data: Any = None
    for attempt in range(1, max_attempts + 1):
        te.attempts = attempt
        try:
            data = await asyncio.wait_for(spec.handler(args, ctx), timeout=timeout + 2)
            last_error = None
            break
        except TimeoutError:
            last_error = ToolError("timeout", f"The tool timed out after {timeout:.0f}s", retryable=True)
        except ToolError as exc:
            last_error = exc
        except Exception as exc:  # noqa: BLE001 - never leak internals
            LOGGER.warning("tool %s crashed: %s", tool_key, type(exc).__name__)
            last_error = ToolError("internal_error", "The tool failed unexpectedly")
        if last_error is None or not last_error.retryable or attempt >= max_attempts:
            break
        await asyncio.sleep(min(spec.retry.backoff_seconds * attempt, 5))
    credentials = None
    ctx.credentials = None

    if last_error is not None:
        status = "timeout" if last_error.code == "timeout" else "failed"
        await _finish(db, cc, te, status, code=last_error.code, message=last_error.message, started=started)
        return _err(last_error.code, last_error.message, te)

    # 9. result handling
    warning = validate_output(spec, data)
    result, truncated = _limit_result(data)
    te.output_meta = {**summarize_output(data, truncated), **({"schemaWarning": warning} if warning else {}),
                      "result": result}
    await _finish(db, cc, te, "succeeded", started=started, event="tool_call_completed")
    return ToolOutcome("succeeded", {"result": result}, te.id)


def _limit_result(data: Any) -> tuple[Any, bool]:
    limit = get_settings().tool_max_result_chars_to_llm
    raw = json.dumps(data, default=str)
    if len(raw) <= limit:
        return json.loads(raw), False
    return {"truncated_json": raw[:limit]}, True


def _approval_reason(spec: ToolSpec, binding: AgentToolBinding, args: dict[str, Any], risk: str) -> str | None:
    mode = binding.approval.get("mode") or ("policy" if risk != RISK_READ else "never")
    if mode == "never":
        return None
    if mode == "always":
        return "Approval required for every call of this tool"
    # policy
    if spec.approval_policy:
        reason = spec.approval_policy(args, binding.settings)
        if reason:
            return reason
    if risk == "destructive":
        return "Destructive operation"
    return None


async def _approval_gate(db, cc, spec, binding, te, new_row, args, bound_hash, reason):
    """Returns a ToolOutcome (pending/rejected) or the approved ToolExecution."""
    from app.services.approval_service import create_tool_approval_request, get_approval

    if te is not None and te.approval_id:
        approval = await get_approval(db, cc.tenant_id, te.approval_id)
        if approval is None:
            await _finish(db, cc, te, "failed", code="approval_missing", message="Approval request not found")
            return _err("approval_missing", "Approval request not found", te)
        if approval.status == "pending":
            return ToolOutcome("pending_approval", {}, te.id, approval.id)
        if approval.status == "approved":
            if te.args_hash != bound_hash:
                await _finish(db, cc, te, "denied", code="arguments_changed", message="Arguments differ from what was approved")
                return _err("arguments_changed", "Arguments differ from what was approved", te)
            if te.status == "awaiting_approval":
                te.status = "running"
                await db.flush()
            return te
        msg = f"The action was not approved ({approval.status})"
        await _finish(db, cc, te, "rejected", code="approval_rejected", message=msg, event="tool_call_denied")
        return _err("approval_rejected", msg, te)

    te = new_row("awaiting_approval")
    db.add(te)
    await db.flush()
    masked = sanitize_for_history(args)
    approval = await create_tool_approval_request(
        db, execution_id=cc.workflow_execution_id, tenant_id=cc.tenant_id,
        node_id=f"{cc.node_id}:tool{te.step_index}", attempt=cc.attempt,
        title=f"Approve tool call: {spec.name}",
        description=f"An AI agent wants to run '{spec.key}'. Reason: {reason}. "
                    "Approval applies only to the exact arguments shown.",
        context={"kind": "tool_call", "toolKey": spec.key, "toolVersion": spec.version,
                 "argumentsHash": te.args_hash, "arguments": masked, "reason": reason},
        approval_config=binding.approval,
    )
    te.approval_id = approval.id
    await db.flush()
    await _emit(db, cc, "tool_call_awaiting_approval", te, f"{spec.key} awaiting approval")
    await _commit(db, cc.tenant_id)
    return ToolOutcome("pending_approval", {}, te.id, approval.id)
