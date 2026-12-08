"""Audit logging helper for authentication and organization actions.

Writes go through the normal RLS-protected `audit_logs` table using
whatever session/connection is passed in (the restricted `agentsphere_app`
role in production) -- see the `13c850b09803` migration for the policy
fix that allows platform-level (`tenant_id IS NULL`) rows, which most
auth events are, since they happen before any tenant context exists.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import AuditLog


async def record_audit_event(
    db: AsyncSession,
    *,
    action: str,
    resource_type: str,
    tenant_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    resource_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> None:
    """Adds an `AuditLog` row to the current session. Does not commit --
    callers persist it together with the rest of their transaction, so a
    failed request doesn't leave an orphaned "success" audit entry.

    Never pass tokens, passwords, or other secrets in `metadata`.
    """
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            audit_metadata=metadata or {},
            ip_address=ip_address,
        )
    )
