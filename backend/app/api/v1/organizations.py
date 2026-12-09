import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.core.tenant_context import get_user_db_context
from app.models.identity import Membership, MembershipStatus, Role, Tenant, TenantStatus
from app.schemas.organization import (
    OrganizationCreate,
    OrganizationRead,
    OrganizationSwitchResponse,
)

router = APIRouter(prefix="/organizations", tags=["organizations"])


def _to_read(tenant: Tenant, role_name: str) -> OrganizationRead:
    return OrganizationRead(
        id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        description=tenant.description,
        status=tenant.status.value,
        role=role_name,
        createdAt=tenant.created_at,
        updatedAt=tenant.updated_at,
    )


@router.post("", response_model=OrganizationRead, status_code=status.HTTP_201_CREATED)
async def create_organization(
    payload: OrganizationCreate,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> OrganizationRead:
    """Creates a new organization (tenant), automatically making the
    creator its `owner`. Fully transactional: tenant, membership, and the
    audit log entry are all written in the same database transaction and
    committed together (or not at all)."""
    existing = await db.execute(select(Tenant.id).where(Tenant.slug == payload.slug))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An organization with this slug already exists",
        )

    owner_role = (
        await db.execute(
            select(Role).where(Role.tenant_id.is_(None), Role.name == "owner")
        )
    ).scalar_one_or_none()
    if owner_role is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Owner role template missing; run `python -m app.db.seed`",
        )

    tenant = Tenant(
        name=payload.name,
        slug=payload.slug,
        description=payload.description,
        status=TenantStatus.active,
    )
    db.add(tenant)
    await db.flush()  # populates tenant.id

    # Establish tenant context for the rest of this transaction: this is
    # self-derived from the row we *just* created (and own), not a
    # client-supplied tenant id -- required for the membership/audit-log
    # inserts below to satisfy their RLS WITH CHECK policies.
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(tenant.id)},
    )

    from app.billing.subscriptions import assign_default_subscription

    await assign_default_subscription(db, tenant.id, user_id)

    membership = Membership(
        tenant_id=tenant.id,
        user_id=user_id,
        role_id=owner_role.id,
        status=MembershipStatus.active,
        joined_at=datetime.now(UTC),
    )
    db.add(membership)

    await record_audit_event(
        db,
        action="organization.created",
        resource_type="tenant",
        resource_id=str(tenant.id),
        tenant_id=tenant.id,
        user_id=user_id,
    )

    await db.flush()
    await db.refresh(tenant, attribute_names=["created_at", "updated_at"])
    await db.commit()

    return _to_read(tenant, owner_role.name)


@router.get("", response_model=list[OrganizationRead])
async def list_organizations(
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> list[OrganizationRead]:
    """Returns every organization the authenticated user has an active
    membership in. Relies on the `memberships` RLS policy's `user_id =
    current_setting('app.current_user_id')` clause -- set by
    `get_user_db_context` -- so a user can discover their own memberships
    across tenants without a single tenant context being resolved yet."""
    result = await db.execute(
        select(Membership, Tenant, Role)
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .join(Role, Role.id == Membership.role_id)
        .where(
            Membership.user_id == user_id, Membership.status == MembershipStatus.active
        )
        .order_by(Tenant.name)
    )
    return [_to_read(tenant, role.name) for _membership, tenant, role in result.all()]


async def _get_verified_membership(
    db: AsyncSession, organization_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[Membership, Tenant, Role]:
    result = await db.execute(
        select(Membership, Tenant, Role)
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .join(Role, Role.id == Membership.role_id)
        .where(
            Membership.tenant_id == organization_id,
            Membership.user_id == user_id,
            Membership.status == MembershipStatus.active,
        )
    )
    row = result.first()
    if row is None:
        # 404, not 403: never confirm whether the organization exists to
        # a non-member.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found"
        )
    return row


@router.get("/{organization_id}", response_model=OrganizationRead)
async def get_organization(
    organization_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> OrganizationRead:
    _membership, tenant, role = await _get_verified_membership(
        db, organization_id, user_id
    )
    return _to_read(tenant, role.name)


@router.post("/{organization_id}/switch", response_model=OrganizationSwitchResponse)
async def switch_organization(
    organization_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> OrganizationSwitchResponse:
    """Verifies the caller has an active membership in `organization_id`
    before confirming the switch. AgentSphere's tenant-context mechanism
    (`X-Tenant-Id` header, re-verified against `Membership` on *every*
    request by `get_tenant_context`) is the actual enforcement point --
    this endpoint exists purely to give the client explicit
    membership-verified confirmation before it starts sending that
    header, never accepting the organization id as authorization on its
    own."""
    _membership, tenant, role = await _get_verified_membership(
        db, organization_id, user_id
    )
    # Membership just verified above, so it's safe to self-derive the
    # tenant context here (not client-supplied trust) in order to satisfy
    # the audit_logs RLS WITH CHECK policy for this tenant-scoped insert.
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(tenant.id)},
    )
    await record_audit_event(
        db,
        action="organization.switched",
        resource_type="tenant",
        resource_id=str(tenant.id),
        tenant_id=tenant.id,
        user_id=user_id,
    )
    await db.commit()
    return OrganizationSwitchResponse(organization=_to_read(tenant, role.name))
