"""Role/permission-based authorization dependencies.

These build on `TenantContext` (never on a client-supplied role/tenant):
`TenantContext.role_id` comes from a verified, active `Membership` row, so
checking that role's permissions here is still fully server-derived.
"""

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.tenant_context import (
    TenantContext,
    get_tenant_context,
    get_tenant_context_for_stream,
)
from app.models.identity import Permission, Role, RolePermission


async def _get_role_name(db: AsyncSession, role_id) -> str | None:
    result = await db.execute(select(Role.name).where(Role.id == role_id))
    return result.scalar_one_or_none()


async def _role_has_permission(db: AsyncSession, role_id, permission_name: str) -> bool:
    result = await db.execute(
        select(RolePermission.id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(RolePermission.role_id == role_id, Permission.name == permission_name)
    )
    return result.first() is not None


def require_permission(
    permission_name: str,
) -> Callable[..., Coroutine[Any, Any, TenantContext]]:
    """FastAPI dependency factory: 403s unless the caller's membership
    role is granted `permission_name` (via `role_permissions`)."""

    async def _dependency(
        db: AsyncSession = Depends(get_db),
        tenant_ctx: TenantContext = Depends(get_tenant_context),
    ) -> TenantContext:
        if not await _role_has_permission(db, tenant_ctx.role_id, permission_name):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission '{permission_name}'",
            )
        return tenant_ctx

    return _dependency


def require_role(
    *role_names: str,
) -> Callable[..., Coroutine[Any, Any, TenantContext]]:
    """FastAPI dependency factory: 403s unless the caller's membership
    role name is one of `role_names` (e.g. `require_role("owner", "admin")`)."""

    async def _dependency(
        db: AsyncSession = Depends(get_db),
        tenant_ctx: TenantContext = Depends(get_tenant_context),
    ) -> TenantContext:
        role_name = await _get_role_name(db, tenant_ctx.role_id)
        if role_name not in role_names:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires one of roles {list(role_names)}",
            )
        return tenant_ctx

    return _dependency


def require_permission_for_stream(
    permission_name: str,
) -> Callable[..., Coroutine[Any, Any, TenantContext]]:
    """RBAC dependency variant for SSE/EventSource endpoints."""

    async def _dependency(
        db: AsyncSession = Depends(get_db),
        tenant_ctx: TenantContext = Depends(get_tenant_context_for_stream),
    ) -> TenantContext:
        if not await _role_has_permission(db, tenant_ctx.role_id, permission_name):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission '{permission_name}'",
            )
        return tenant_ctx

    return _dependency
