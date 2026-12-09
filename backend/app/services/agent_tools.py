"""Validation of the tool configuration attached to an agent version."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import connections as conn_service
from app.tools.registry import get_tool

APPROVAL_MODES = {"never", "always", "policy"}


class ToolConfigError(Exception):
    pass


def _list_of_str(value: Any, label: str) -> None:
    if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
        raise ToolConfigError(f"{label} must be a list of strings")


async def validate_tool_configs(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, tools, role_id=None
) -> None:
    from app.services.tool_runtime import user_has_permissions

    seen: set[str] = set()
    for tool in tools:
        if tool.tool_key == "knowledge.search":
            raise ToolConfigError("'knowledge.search' is provided automatically when knowledge bases are assigned")
        spec = get_tool(tool.tool_key)
        if spec is None:
            raise ToolConfigError(f"Unknown tool '{tool.tool_key}'")
        if tool.tool_key in seen:
            raise ToolConfigError(f"Tool '{tool.tool_key}' is configured twice")
        seen.add(tool.tool_key)
        cfg = tool.configuration or {}
        unknown = set(cfg) - {"connectionId", "settings", "approval", "limits", "enabled"}
        if unknown:
            raise ToolConfigError(f"Unknown configuration keys for '{tool.tool_key}': {sorted(unknown)}")
        if "write" in tool.permissions and not await user_has_permissions(
            db, tenant_id, user_id, ["tool:manage"]
        ):
            raise ToolConfigError("Granting write access to a tool requires the tool:manage permission")

        settings = cfg.get("settings") or {}
        if not isinstance(settings, dict):
            raise ToolConfigError("settings must be an object")
        if spec.validate_settings:
            try:
                spec.validate_settings(settings)
            except ValueError as exc:
                raise ToolConfigError(f"{tool.tool_key}: {exc}") from exc

        approval = cfg.get("approval") or {}
        if approval:
            if approval.get("mode", "policy") not in APPROVAL_MODES:
                raise ToolConfigError("approval.mode must be never, always or policy")
            if "approverRoles" in approval:
                _list_of_str(approval["approverRoles"], "approval.approverRoles")
            if "assigneeUserIds" in approval:
                _list_of_str(approval["assigneeUserIds"], "approval.assigneeUserIds")
            n = approval.get("requiredApprovals", 1)
            if not isinstance(n, int) or not 1 <= n <= 5:
                raise ToolConfigError("approval.requiredApprovals must be 1-5")
            th = approval.get("timeoutHours")
            if th is not None and not (isinstance(th, (int, float)) and 0 < th <= 720):
                raise ToolConfigError("approval.timeoutHours must be between 0 and 720")

        limits = cfg.get("limits") or {}
        if limits:
            t = limits.get("timeoutSeconds")
            if t is not None and not (isinstance(t, (int, float)) and 1 <= t <= 60):
                raise ToolConfigError("limits.timeoutSeconds must be 1-60")
            m = limits.get("maxCalls")
            if m is not None and not (isinstance(m, int) and 1 <= m <= 25):
                raise ToolConfigError("limits.maxCalls must be 1-25")

        if cfg.get("connectionId"):
            try:
                conn_id = uuid.UUID(str(cfg["connectionId"]))
            except ValueError as exc:
                raise ToolConfigError("connectionId must be a UUID") from exc
            conn = await conn_service.get_connection(db, tenant_id, conn_id)
            if conn is None or conn.status == "revoked":
                raise ToolConfigError("The selected connection does not exist")
            if spec.provider and conn.provider != spec.provider:
                raise ToolConfigError(f"'{tool.tool_key}' needs a '{spec.provider}' connection")
            if not conn_service.can_use(conn, user_id):
                raise ToolConfigError("You are not allowed to use that connection")
        elif not spec.provider and cfg.get("connectionId"):
            raise ToolConfigError(f"'{tool.tool_key}' does not use a connection")


async def validate_knowledge_bases(db: AsyncSession, tenant_id: uuid.UUID, kbs) -> None:
    """Assigned knowledge bases must exist in this tenant; retrieval config must be valid."""
    from app.kb.errors import KbError
    from app.kb.retrieval import RetrievalParams, authorized_knowledge_bases
    seen: set[uuid.UUID] = set()
    for kb in kbs:
        if kb.knowledge_base_id in seen:
            raise ToolConfigError("A knowledge base is assigned twice")
        seen.add(kb.knowledge_base_id)
        try:
            RetrievalParams.resolve(kb.retrieval_configuration)
        except KbError as exc:
            raise ToolConfigError(exc.message) from exc
        unknown = set(kb.retrieval_configuration) - {"topK", "similarityThreshold", "rerank", "documentIds"}
        if unknown:
            raise ToolConfigError(f"Unknown retrieval settings: {sorted(unknown)}")
    if seen:
        stmt = text("SELECT id FROM knowledge_bases WHERE tenant_id = :t AND id = ANY(:ids)").bindparams(
            bindparam("ids", type_=ARRAY(PG_UUID(as_uuid=True))))
        exists = set((await db.execute(stmt, {"t": tenant_id, "ids": list(seen)})).scalars())
        if exists != seen:
            raise ToolConfigError("One of the selected knowledge bases does not exist")
