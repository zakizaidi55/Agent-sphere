import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, get_current_user, get_current_user_for_stream
from app.models.identity import Membership, MembershipStatus, Tenant, TenantStatus


@dataclass(frozen=True)
class TenantContext:
    """The authenticated user's verified, membership-backed tenant
    context for the current request. Every tenant-scoped query/mutation
    should depend on this instead of trusting any client-supplied tenant
    id directly."""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role_id: uuid.UUID
    membership_status: MembershipStatus


# Paths that stay reachable while a workspace is deactivated/archived, so owners can see
# the state and reactivate it, and users can still switch to another workspace.
INACTIVE_ALLOWED_PREFIXES = ("/api/v1/workspace", "/api/v1/organizations", "/api/v1/usage", "/api/v1/plans",
                             "/api/v1/subscription", "/api/v1/auth")


async def get_tenant_context(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> TenantContext:
    """Resolve the active tenant for this request from the user's
    `Membership` rows — never from the client-supplied header alone.

    `X-Tenant-Id` (when present) is only a *hint* selecting which of the
    user's memberships to activate when a user belongs to more than one
    tenant; it is always cross-checked against a real, active Membership
    row before being trusted. If omitted, and the user has exactly one
    active membership, that tenant is used automatically.
    """
    user_id = uuid.UUID(current_user.user_id)

    # Set the user context *before* querying Membership: the memberships
    # RLS policy only allows a row through if `tenant_id` matches the
    # (not-yet-known) active tenant OR `user_id` matches this setting —
    # so this must be populated first, otherwise the user couldn't even
    # discover their own memberships to resolve a tenant in the first
    # place.
    await db.execute(
        text("SELECT set_config('app.current_user_id', :user_id, true)"),
        {"user_id": str(user_id)},
    )

    query = select(Membership).where(
        Membership.user_id == user_id,
        Membership.status == MembershipStatus.active,
    )
    if x_tenant_id:
        try:
            hinted_tenant_id = uuid.UUID(x_tenant_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid X-Tenant-Id header",
            ) from exc
        query = query.where(Membership.tenant_id == hinted_tenant_id)

    result = await db.execute(query)
    memberships = result.scalars().all()

    if not memberships:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active membership for the requested tenant",
        )
    if len(memberships) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "User belongs to multiple tenants; "
                "specify X-Tenant-Id to select one"
            ),
        )

    membership = memberships[0]

    # Transaction-scoped (SET LOCAL-equivalent) session variable consumed
    # by PostgreSQL row-level-security policies on tenant-owned tables.
    # `is_local=true` means this is automatically cleared when this
    # request's transaction commits/rolls back, so pooled connections
    # never leak tenant context into the next request.
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(membership.tenant_id)},
    )

    tenant_status = (await db.execute(
        select(Tenant.status).where(Tenant.id == membership.tenant_id))).scalar_one_or_none()
    if tenant_status is not None and tenant_status != TenantStatus.active and not (
        request.url.path.startswith(INACTIVE_ALLOWED_PREFIXES)
    ):
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail={"code": "workspace_inactive", "message": f"This workspace is {tenant_status.value}.",
                    "workspaceStatus": tenant_status.value},
        )

    return TenantContext(
        user_id=user_id,
        tenant_id=membership.tenant_id,
        role_id=membership.role_id,
        membership_status=membership.status,
    )


async def get_tenant_context_for_stream(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user_for_stream),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> TenantContext:
    """Stream-compatible variant of tenant context resolution.

    Shares the same membership-backed tenant validation as
    `get_tenant_context`, but allows auth via query-token fallback used by
    browser EventSource clients.
    """
    return await get_tenant_context(
        request=request,
        db=db,
        current_user=current_user,
        x_tenant_id=x_tenant_id,
    )


async def get_user_db_context(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> uuid.UUID:
    """Lightweight counterpart to `get_tenant_context` for endpoints that
    operate at the *user* level and don't yet have (or need) a single
    resolved tenant -- e.g. listing which organizations a user belongs to,
    or creating a brand new organization. Sets `app.current_user_id` (so
    the `memberships` RLS policy lets the user see their own rows) without
    requiring/resolving a single active membership.

    Returns the verified user id.
    """
    user_id = uuid.UUID(current_user.user_id)
    await db.execute(
        text("SELECT set_config('app.current_user_id', :user_id, true)"),
        {"user_id": str(user_id)},
    )
    return user_id
