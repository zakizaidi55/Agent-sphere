"""Membership management: list members, invite, accept invitations,
change roles, suspend/reactivate, and remove members.

Unlike `app/api/v1/organizations.py`'s existing endpoints (which also use
`get_user_db_context`), these routes take the organization id from the
URL path rather than resolving it from `X-Tenant-Id` -- so permission
checks here are self-contained: every mutating endpoint re-verifies the
caller's own active membership in `organization_id` and its role's
permissions before touching anything, the same way
`require_permission`/`get_tenant_context` do for header-resolved tenant
context elsewhere in the app.
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.quota import check_static
from app.core.audit import record_audit_event
from app.core.authorization import _role_has_permission
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import (
    CurrentUser,
    generate_invitation_token,
    get_current_user,
    hash_opaque_token,
)
from app.core.tenant_context import get_user_db_context
from app.models.identity import (
    Invitation,
    InvitationStatus,
    Membership,
    MembershipStatus,
    Role,
    User,
)
from app.schemas.membership import (
    InvitationAcceptRequest,
    InvitationCreate,
    InvitationCreateResponse,
    InvitationRead,
    MembershipRead,
    MembershipRoleUpdate,
    MembershipStatusUpdate,
)

router = APIRouter(prefix="/organizations/{organization_id}/members", tags=["memberships"])
invitations_router = APIRouter(prefix="/invitations", tags=["memberships"])

settings = get_settings()

_GENERIC_INVITATION_ERROR = HTTPException(
    status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired invitation"
)


def _to_membership_read(
    membership: Membership, user: User, role: Role
) -> MembershipRead:
    return MembershipRead(
        id=membership.id,
        userId=membership.user_id,
        email=user.email,
        firstName=user.first_name,
        lastName=user.last_name,
        roleId=membership.role_id,
        roleName=role.name,
        status=membership.status.value,
        joinedAt=membership.joined_at,
        createdAt=membership.created_at,
    )


async def _verify_active_membership(
    db: AsyncSession, organization_id: uuid.UUID, user_id: uuid.UUID
) -> Membership:
    result = await db.execute(
        select(Membership).where(
            Membership.tenant_id == organization_id,
            Membership.user_id == user_id,
            Membership.status == MembershipStatus.active,
        )
    )
    membership = result.scalar_one_or_none()
    if membership is None:
        # 404, not 403: never confirm the organization's existence to a
        # non-member.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found"
        )
    return membership


async def _require_permission_in_org(
    db: AsyncSession,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    permission_name: str,
) -> Membership:
    membership = await _verify_active_membership(db, organization_id, user_id)
    if not await _role_has_permission(db, membership.role_id, permission_name):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing required permission '{permission_name}'",
        )
    # Self-derived from the membership just verified above -- required so
    # the RLS-protected reads/writes below (other members' `memberships`
    # rows, `audit_logs`) are visible/insertable for this transaction.
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(organization_id)},
    )
    return membership


async def _get_membership_in_org(
    db: AsyncSession, organization_id: uuid.UUID, membership_id: uuid.UUID
) -> Membership:
    membership = await db.get(Membership, membership_id)
    if membership is None or membership.tenant_id != organization_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Membership not found"
        )
    return membership


async def _get_owner_role(db: AsyncSession) -> Role:
    role = (
        await db.execute(select(Role).where(Role.tenant_id.is_(None), Role.name == "owner"))
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Owner role template missing; run `python -m app.db.seed`",
        )
    return role


async def _ensure_not_last_owner(
    db: AsyncSession, organization_id: uuid.UUID, excluding_membership_id: uuid.UUID
) -> None:
    """Raises 409 if `excluding_membership_id` is (or is about to stop
    being) the organization's only active owner."""
    owner_role = await _get_owner_role(db)
    remaining_owners = (
        await db.execute(
            select(func.count())
            .select_from(Membership)
            .where(
                Membership.tenant_id == organization_id,
                Membership.role_id == owner_role.id,
                Membership.status == MembershipStatus.active,
                Membership.id != excluding_membership_id,
            )
        )
    ).scalar_one()
    if remaining_owners < 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot remove or demote the organization's last owner",
        )


@router.get("", response_model=list[MembershipRead])
async def list_members(
    organization_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> list[MembershipRead]:
    """Any active member may view the member list -- viewing teammates is
    not treated as a sensitive action requiring `tenant:manage_members`."""
    await _verify_active_membership(db, organization_id, user_id)
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(organization_id)},
    )
    result = await db.execute(
        select(Membership, User, Role)
        .join(User, User.id == Membership.user_id)
        .join(Role, Role.id == Membership.role_id)
        .where(Membership.tenant_id == organization_id)
        .order_by(Membership.created_at)
    )
    await db.commit()
    return [_to_membership_read(m, u, r) for m, u, r in result.all()]


@router.post(
    "/invitations",
    response_model=InvitationCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_invitation(
    organization_id: uuid.UUID,
    payload: InvitationCreate,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> InvitationCreateResponse:
    inviter_membership = await _require_permission_in_org(
        db, organization_id, user_id, "tenant:manage_members"
    )

    email = payload.email.lower()

    role = (
        await db.execute(
            select(Role).where(Role.tenant_id.is_(None), Role.name == payload.role_name)
        )
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown role {payload.role_name!r}",
        )
    if role.name == "owner" and not await _role_has_permission(
        db, inviter_membership.role_id, "tenant:manage_roles"
    ):
        # Closes a privilege-escalation path: an "admin" has
        # tenant:manage_members but NOT tenant:manage_roles per the seeded
        # permission matrix, so they must not be able to grant "owner" to
        # a new invitee.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an owner can invite another owner",
        )

    existing_user = (
        await db.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()
    if existing_user is not None:
        duplicate = (
            await db.execute(
                select(Membership.id).where(
                    Membership.tenant_id == organization_id,
                    Membership.user_id == existing_user.id,
                )
            )
        ).scalar_one_or_none()
        if duplicate is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This user is already a member of the organization",
            )

    duplicate_invite = (
        await db.execute(
            select(Invitation.id).where(
                Invitation.tenant_id == organization_id,
                Invitation.email == email,
                Invitation.status == InvitationStatus.pending,
            )
        )
    ).scalar_one_or_none()
    if duplicate_invite is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An invitation is already pending for this email",
        )

    await check_static(db, organization_id, "members")  # seats = active members + pending invitations
    raw_token, token_hash = generate_invitation_token()
    expires_at = datetime.now(UTC) + timedelta(days=settings.invitation_expire_days)
    invitation = Invitation(
        tenant_id=organization_id,
        email=email,
        role_id=role.id,
        token_hash=token_hash,
        invited_by=user_id,
        expires_at=expires_at,
        status=InvitationStatus.pending,
    )
    db.add(invitation)

    await record_audit_event(
        db,
        action="membership.invited",
        resource_type="invitation",
        tenant_id=organization_id,
        user_id=user_id,
        metadata={"email": email, "role": role.name},
    )

    await db.flush()
    await db.refresh(invitation, attribute_names=["created_at"])
    await db.commit()

    return InvitationCreateResponse(
        invitation=InvitationRead(
            id=invitation.id,
            email=invitation.email,
            roleName=role.name,
            status=invitation.status.value,
            expiresAt=invitation.expires_at,
            createdAt=invitation.created_at,
        ),
        token=raw_token,
    )


@invitations_router.post("/reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject_invitation(
    payload: InvitationAcceptRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> None:
    """The invitee declines. Only the user the invitation was issued to can decline it."""
    invitation = (await db.execute(
        select(Invitation).where(Invitation.token_hash == hash_opaque_token(payload.token))
    )).scalar_one_or_none()
    if invitation is None or invitation.status != InvitationStatus.pending:
        raise _GENERIC_INVITATION_ERROR
    user_id = uuid.UUID(current_user.user_id)
    await db.execute(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": str(user_id)})
    user = await db.get(User, user_id)
    if user is None or user.email.lower() != invitation.email.lower():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="This invitation was issued to a different email address")
    await db.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(invitation.tenant_id)})
    invitation.status = InvitationStatus.declined
    await record_audit_event(db, action="membership.invitation_declined", resource_type="invitation",
                             resource_id=str(invitation.id), tenant_id=invitation.tenant_id, user_id=user_id,
                             metadata={"email": invitation.email})
    await db.commit()


@invitations_router.post("/accept", response_model=MembershipRead)
async def accept_invitation(
    payload: InvitationAcceptRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> MembershipRead:
    token_hash = hash_opaque_token(payload.token)
    invitation = (
        await db.execute(select(Invitation).where(Invitation.token_hash == token_hash))
    ).scalar_one_or_none()
    if invitation is None or invitation.status != InvitationStatus.pending:
        raise _GENERIC_INVITATION_ERROR

    now = datetime.now(UTC)
    if invitation.expires_at < now:
        invitation.status = InvitationStatus.expired
        await db.commit()
        raise _GENERIC_INVITATION_ERROR

    user_id = uuid.UUID(current_user.user_id)
    await db.execute(
        text("SELECT set_config('app.current_user_id', :user_id, true)"),
        {"user_id": str(user_id)},
    )
    user = await db.get(User, user_id)
    if user is None or user.email.lower() != invitation.email.lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation was issued to a different email address",
        )

    existing_membership = (
        await db.execute(
            select(Membership.id).where(
                Membership.tenant_id == invitation.tenant_id,
                Membership.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if existing_membership is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already a member of this organization",
        )

    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(invitation.tenant_id)},
    )

    membership = Membership(
        tenant_id=invitation.tenant_id,
        user_id=user_id,
        role_id=invitation.role_id,
        status=MembershipStatus.active,
        joined_at=now,
    )
    db.add(membership)
    invitation.status = InvitationStatus.accepted
    invitation.accepted_at = now

    await record_audit_event(
        db,
        action="membership.invitation_accepted",
        resource_type="membership",
        tenant_id=invitation.tenant_id,
        user_id=user_id,
    )

    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already a member of this organization",
        ) from exc

    role = await db.get(Role, invitation.role_id)
    await db.refresh(membership, attribute_names=["created_at"])
    await db.commit()

    return _to_membership_read(membership, user, role)


@router.patch("/{membership_id}/role", response_model=MembershipRead)
async def change_member_role(
    organization_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: MembershipRoleUpdate,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> MembershipRead:
    # Changing roles (including granting "owner") requires
    # tenant:manage_roles, which only the seeded "owner" role has -- an
    # "admin" (tenant:manage_members only) cannot use this endpoint to
    # escalate anyone's privileges.
    await _require_permission_in_org(db, organization_id, user_id, "tenant:manage_roles")

    membership = await _get_membership_in_org(db, organization_id, membership_id)
    new_role = (
        await db.execute(
            select(Role).where(Role.tenant_id.is_(None), Role.name == payload.role_name)
        )
    ).scalar_one_or_none()
    if new_role is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown role {payload.role_name!r}",
        )

    old_role = await db.get(Role, membership.role_id)
    if old_role.name == "owner" and new_role.name != "owner":
        await _ensure_not_last_owner(db, organization_id, membership.id)

    membership.role_id = new_role.id

    await record_audit_event(
        db,
        action="membership.role_changed",
        resource_type="membership",
        resource_id=str(membership.id),
        tenant_id=organization_id,
        user_id=user_id,
        metadata={"from": old_role.name, "to": new_role.name},
    )

    await db.flush()
    user = await db.get(User, membership.user_id)
    await db.refresh(membership, attribute_names=["updated_at"])
    await db.commit()

    return _to_membership_read(membership, user, new_role)


@router.patch("/{membership_id}/status", response_model=MembershipRead)
async def change_member_status(
    organization_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: MembershipStatusUpdate,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> MembershipRead:
    await _require_permission_in_org(db, organization_id, user_id, "tenant:manage_members")

    membership = await _get_membership_in_org(db, organization_id, membership_id)
    new_status = MembershipStatus(payload.status)

    role = await db.get(Role, membership.role_id)
    if new_status == MembershipStatus.suspended and role.name == "owner":
        await _ensure_not_last_owner(db, organization_id, membership.id)

    old_status = membership.status
    if new_status == MembershipStatus.active and old_status != MembershipStatus.active:
        await check_static(db, organization_id, "members")  # reactivation takes a seat
    membership.status = new_status

    await record_audit_event(
        db,
        action="membership.status_changed",
        resource_type="membership",
        resource_id=str(membership.id),
        tenant_id=organization_id,
        user_id=user_id,
        metadata={"from": old_status.value, "to": new_status.value},
    )

    await db.flush()
    user = await db.get(User, membership.user_id)
    await db.refresh(membership, attribute_names=["updated_at"])
    await db.commit()

    return _to_membership_read(membership, user, role)


@router.delete("/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    organization_id: uuid.UUID,
    membership_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> None:
    await _require_permission_in_org(db, organization_id, user_id, "tenant:manage_members")

    membership = await _get_membership_in_org(db, organization_id, membership_id)
    role = await db.get(Role, membership.role_id)
    if role.name == "owner":
        await _ensure_not_last_owner(db, organization_id, membership.id)

    await record_audit_event(
        db,
        action="membership.removed",
        resource_type="membership",
        resource_id=str(membership.id),
        tenant_id=organization_id,
        user_id=user_id,
    )

    await db.delete(membership)
    await db.commit()
