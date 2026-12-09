"""Workspace (tenant) settings, lifecycle, ownership, invitations and audit.

The workspace *is* the tenant: the active one is resolved server-side from a
verified membership (never from a client-supplied id). Member CRUD, role changes,
suspension and removal stay in `/organizations/{id}/members` (Milestone 4.1)."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import quota
from app.billing import usage as usage_lib
from app.core.audit import record_audit_event
from app.core.authorization import require_permission
from app.core.database import get_db
from app.core.tenant_context import TenantContext
from app.models.identity import (
    AuditLog, Invitation, InvitationStatus, Membership, MembershipStatus, Permission, Role, RolePermission, Tenant,
    TenantStatus, User,
)

router = APIRouter(prefix="/workspace", tags=["workspace"])


async def _commit(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    from sqlalchemy import text

    await db.commit()
    await db.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant_id)})


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)


class ConfirmName(BaseModel):
    confirmName: str


class TransferRequest(BaseModel):
    membershipId: uuid.UUID


class ExtendInvitation(BaseModel):
    days: int = Field(default=7, ge=1, le=30)


async def _tenant(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    t = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if t is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return t


async def _role_name(db: AsyncSession, role_id: uuid.UUID) -> str:
    return (await db.execute(select(Role.name).where(Role.id == role_id))).scalar_one()


def _read(t: Tenant, role: str, plan: Any, members: int) -> dict[str, Any]:
    return {"id": t.id, "name": t.name, "slug": t.slug, "description": t.description, "status": t.status.value,
            "role": role, "memberCount": members, "createdAt": t.created_at, "updatedAt": t.updated_at,
            "plan": {"key": plan.plan_key, "name": plan.plan_name, "status": plan.status}}


@router.get("")
async def get_workspace(db: AsyncSession = Depends(get_db),
                        ctx: TenantContext = Depends(require_permission("workspace:read"))):
    from app.billing.plans import resolve_plan

    t = await _tenant(db, ctx.tenant_id)
    members = (await db.execute(select(func.count()).select_from(Membership).where(
        Membership.tenant_id == ctx.tenant_id, Membership.status == MembershipStatus.active))).scalar_one()
    out = _read(t, await _role_name(db, ctx.role_id), await resolve_plan(db, ctx.tenant_id), members)
    # What the caller's role may do — lets the UI hide navigation/actions. Display only: every API
    # still enforces permissions server-side.
    out["permissions"] = sorted((await db.execute(
        select(Permission.name).join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == ctx.role_id))).scalars())
    user = (await db.execute(select(User).where(User.id == ctx.user_id))).scalar_one_or_none()
    out["user"] = {"id": ctx.user_id, "email": user.email if user else None,
                   "name": " ".join(p for p in ((user.first_name, user.last_name) if user else ()) if p) or None}
    return out


@router.patch("")
async def update_workspace(payload: WorkspaceUpdate, db: AsyncSession = Depends(get_db),
                           ctx: TenantContext = Depends(require_permission("workspace:manage"))):
    t = await _tenant(db, ctx.tenant_id)
    changed: dict[str, Any] = {}
    if payload.name is not None and payload.name.strip() != t.name:
        changed["name"] = {"from": t.name, "to": payload.name.strip()}
        t.name = payload.name.strip()
    if payload.description is not None and payload.description != t.description:
        changed["description"] = True
        t.description = payload.description
    if changed:
        await record_audit_event(db, action="workspace.updated", resource_type="tenant", resource_id=str(t.id),
                                 tenant_id=t.id, user_id=ctx.user_id, metadata={"changed": changed})
    await db.flush()
    await _commit(db, ctx.tenant_id)
    await db.refresh(t)
    from app.billing.plans import resolve_plan

    members = (await db.execute(select(func.count()).select_from(Membership).where(
        Membership.tenant_id == ctx.tenant_id, Membership.status == MembershipStatus.active))).scalar_one()
    return _read(t, await _role_name(db, ctx.role_id), await resolve_plan(db, ctx.tenant_id), members)


# ----------------------------------------------------------------- lifecycle


@router.post("/deactivate")
async def deactivate(payload: ConfirmName, db: AsyncSession = Depends(get_db),
                     ctx: TenantContext = Depends(require_permission("workspace:delete"))):
    """Reversible: new work is rejected (API 423, workers refuse) but all data stays and the owner can reactivate."""
    t = await _tenant(db, ctx.tenant_id)
    if payload.confirmName != t.name:
        raise HTTPException(status_code=422, detail="confirmName must match the workspace name exactly")
    if t.status != TenantStatus.active:
        raise HTTPException(status_code=409, detail=f"Workspace is already {t.status.value}")
    t.status = TenantStatus.suspended
    await record_audit_event(db, action="workspace.deactivated", resource_type="tenant", resource_id=str(t.id),
                             tenant_id=t.id, user_id=ctx.user_id)
    await db.flush()
    await _commit(db, ctx.tenant_id)
    return {"status": t.status.value}


@router.post("/reactivate")
async def reactivate(db: AsyncSession = Depends(get_db),
                     ctx: TenantContext = Depends(require_permission("workspace:delete"))):
    t = await _tenant(db, ctx.tenant_id)
    if t.status != TenantStatus.suspended:
        raise HTTPException(status_code=409, detail="Only a deactivated workspace can be reactivated")
    t.status = TenantStatus.active
    await record_audit_event(db, action="workspace.reactivated", resource_type="tenant", resource_id=str(t.id),
                             tenant_id=t.id, user_id=ctx.user_id)
    await db.flush()
    await _commit(db, ctx.tenant_id)
    return {"status": t.status.value}


@router.delete("")
async def delete_workspace(payload: ConfirmName, db: AsyncSession = Depends(get_db),
                           ctx: TenantContext = Depends(require_permission("workspace:delete"))):
    """Soft delete: the workspace is archived (inaccessible, all work refused). Data is retained; permanent
    purging is a platform-operator task and is intentionally not exposed through this API."""
    t = await _tenant(db, ctx.tenant_id)
    if payload.confirmName != t.name:
        raise HTTPException(status_code=422, detail="confirmName must match the workspace name exactly")
    if t.status == TenantStatus.archived:
        raise HTTPException(status_code=409, detail="Workspace is already archived")
    t.status = TenantStatus.archived
    await record_audit_event(db, action="workspace.archived", resource_type="tenant", resource_id=str(t.id),
                             tenant_id=t.id, user_id=ctx.user_id)
    await db.flush()
    await _commit(db, ctx.tenant_id)
    return {"status": t.status.value}


# ----------------------------------------------------------- ownership transfer


@router.post("/transfer-ownership")
async def transfer_ownership(payload: TransferRequest, db: AsyncSession = Depends(get_db),
                             ctx: TenantContext = Depends(require_permission("workspace:transfer"))):
    """The current owner hands ownership to another *active* member and becomes an admin."""
    owner_role = (await db.execute(select(Role).where(Role.tenant_id.is_(None), Role.name == "owner"))).scalar_one()
    admin_role = (await db.execute(select(Role).where(Role.tenant_id.is_(None), Role.name == "admin"))).scalar_one()
    me = (await db.execute(select(Membership).where(Membership.tenant_id == ctx.tenant_id,
                                                    Membership.user_id == ctx.user_id).with_for_update())).scalar_one()
    target = (await db.execute(select(Membership).where(
        Membership.id == payload.membershipId, Membership.tenant_id == ctx.tenant_id).with_for_update())
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if target.id == me.id:
        raise HTTPException(status_code=409, detail="You already own this workspace")
    if target.status != MembershipStatus.active:
        raise HTTPException(status_code=409, detail="Ownership can only be transferred to an active member")
    if me.role_id != owner_role.id:
        raise HTTPException(status_code=403, detail="Only an owner can transfer ownership")
    target.role_id = owner_role.id
    me.role_id = admin_role.id
    await record_audit_event(db, action="workspace.ownership_transferred", resource_type="tenant",
                             resource_id=str(ctx.tenant_id), tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                             metadata={"to_user_id": str(target.user_id), "previous_owner_new_role": "admin"})
    await db.flush()
    await _commit(db, ctx.tenant_id)
    return {"newOwnerUserId": target.user_id, "previousOwnerRole": "admin"}


# ------------------------------------------------------------------ invitations


def _inv(i: Invitation, role: str) -> dict[str, Any]:
    expired = i.status == InvitationStatus.pending and i.expires_at < datetime.now(UTC)
    return {"id": i.id, "email": i.email, "roleName": role,
            "status": "expired" if expired else i.status.value, "expiresAt": i.expires_at,
            "createdAt": i.created_at, "invitedBy": i.invited_by}


@router.get("/invitations")
async def list_invitations(include_closed: bool = False, db: AsyncSession = Depends(get_db),
                           ctx: TenantContext = Depends(require_permission("workspace:manage"))):
    q = select(Invitation, Role.name).join(Role, Role.id == Invitation.role_id).where(
        Invitation.tenant_id == ctx.tenant_id)
    if not include_closed:
        q = q.where(Invitation.status == InvitationStatus.pending)
    rows = (await db.execute(q.order_by(Invitation.created_at.desc()))).all()
    return {"items": [_inv(i, r) for i, r in rows]}


async def _get_invitation(db, tenant_id, invitation_id) -> tuple[Invitation, str]:
    row = (await db.execute(select(Invitation, Role.name).join(Role, Role.id == Invitation.role_id).where(
        Invitation.id == invitation_id, Invitation.tenant_id == tenant_id))).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Invitation not found")
    return row[0], row[1]


@router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(invitation_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                            ctx: TenantContext = Depends(require_permission("workspace:manage"))):
    inv, _ = await _get_invitation(db, ctx.tenant_id, invitation_id)
    if inv.status != InvitationStatus.pending:
        raise HTTPException(status_code=409, detail="Only pending invitations can be revoked")
    inv.status = InvitationStatus.revoked
    await record_audit_event(db, action="membership.invitation_revoked", resource_type="invitation",
                             resource_id=str(inv.id), tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                             metadata={"email": inv.email})
    await db.flush()
    await _commit(db, ctx.tenant_id)


@router.post("/invitations/{invitation_id}/extend")
async def extend_invitation(invitation_id: uuid.UUID, payload: ExtendInvitation, db: AsyncSession = Depends(get_db),
                            ctx: TenantContext = Depends(require_permission("workspace:manage"))):
    """Manage expiration: push the expiry out (also reopens an expired, never-accepted invitation —
    which takes a seat again, so the member limit is re-checked)."""
    inv, role = await _get_invitation(db, ctx.tenant_id, invitation_id)
    if inv.status not in {InvitationStatus.pending, InvitationStatus.expired}:
        raise HTTPException(status_code=409, detail="This invitation can no longer be extended")
    if inv.status == InvitationStatus.expired or inv.expires_at < datetime.now(UTC):
        await quota.check_static(db, ctx.tenant_id, "members")
    inv.status = InvitationStatus.pending
    inv.expires_at = datetime.now(UTC) + timedelta(days=payload.days)
    await record_audit_event(db, action="membership.invitation_extended", resource_type="invitation",
                             resource_id=str(inv.id), tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                             metadata={"days": payload.days})
    await db.flush()
    await _commit(db, ctx.tenant_id)
    await db.refresh(inv)
    return _inv(inv, role)


# ------------------------------------------------------------- audit + activity


def _audit(a: AuditLog) -> dict[str, Any]:
    return {"id": a.id, "action": a.action, "resourceType": a.resource_type, "resourceId": a.resource_id,
            "userId": a.user_id, "metadata": a.audit_metadata, "createdAt": a.created_at}


@router.get("/audit-logs")
async def audit_logs(action: str | None = Query(default=None, description="prefix match, e.g. 'membership.'"),
                     user_id: uuid.UUID | None = None, limit: int = Query(default=50, ge=1, le=200),
                     offset: int = Query(default=0, ge=0), db: AsyncSession = Depends(get_db),
                     ctx: TenantContext = Depends(require_permission("audit:read"))):
    conds = [AuditLog.tenant_id == ctx.tenant_id]
    if action:
        conds.append(AuditLog.action.like(action.replace("%", "").replace("_", "\\_") + "%", escape="\\"))
    if user_id:
        conds.append(AuditLog.user_id == user_id)
    total = (await db.execute(select(func.count()).select_from(AuditLog).where(*conds))).scalar_one()
    rows = (await db.execute(select(AuditLog).where(*conds).order_by(AuditLog.created_at.desc())
                             .limit(limit).offset(offset))).scalars().all()
    return {"items": [_audit(a) for a in rows], "total": total}


@router.get("/members/{membership_id}/activity")
async def member_activity(membership_id: uuid.UUID, limit: int = Query(default=50, ge=1, le=200),
                          db: AsyncSession = Depends(get_db),
                          ctx: TenantContext = Depends(require_permission("workspace:manage"))):
    m = (await db.execute(select(Membership).where(Membership.id == membership_id,
                                                   Membership.tenant_id == ctx.tenant_id))).scalar_one_or_none()
    if m is None:
        raise HTTPException(status_code=404, detail="Member not found")
    user = (await db.execute(select(User).where(User.id == m.user_id))).scalar_one()
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.tenant_id == ctx.tenant_id, AuditLog.user_id == m.user_id
    ).order_by(AuditLog.created_at.desc()).limit(limit))).scalars().all()
    return {"member": {"membershipId": m.id, "userId": m.user_id, "email": user.email, "status": m.status.value},
            "items": [_audit(a) for a in rows]}
