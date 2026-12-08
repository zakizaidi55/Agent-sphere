import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.identity import (
    AuditLog,
    Invitation,
    InvitationStatus,
    Membership,
    MembershipStatus,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    Tenant,
    TenantStatus,
    User,
)

pytestmark = pytest.mark.asyncio


async def test_create_user(db_session):
    async with db_session() as session:
        user = User(email="alice@example.com", password_hash="hashed")
        session.add(user)
        await session.commit()
        await session.refresh(user)

        assert user.id is not None
        assert user.is_active is True
        assert user.is_verified is False


async def test_create_tenant(db_session):
    async with db_session() as session:
        tenant = Tenant(name="Acme Inc", slug="acme", status=TenantStatus.active)
        session.add(tenant)
        await session.commit()
        await session.refresh(tenant)

        assert tenant.id is not None
        assert tenant.status == TenantStatus.active


async def test_membership_relationships(db_session):
    async with db_session() as session:
        role = Role(tenant_id=None, name="member-role-a", is_system=True)
        tenant = Tenant(name="Acme", slug="acme-membership", status=TenantStatus.active)
        user = User(email="bob@example.com", password_hash="hashed")
        session.add_all([role, tenant, user])
        await session.flush()

        membership = Membership(
            tenant_id=tenant.id,
            user_id=user.id,
            role_id=role.id,
            status=MembershipStatus.active,
        )
        session.add(membership)
        await session.commit()
        await session.refresh(membership)

        await session.refresh(user, attribute_names=["memberships"])
        await session.refresh(tenant, attribute_names=["memberships"])

        assert membership.tenant_id == tenant.id
        assert membership.user_id == user.id
        assert len(user.memberships) == 1
        assert len(tenant.memberships) == 1


async def test_unique_membership_constraint(db_session):
    async with db_session() as session:
        role = Role(tenant_id=None, name="member-role-b", is_system=True)
        tenant = Tenant(name="Acme", slug="acme-unique", status=TenantStatus.active)
        user = User(email="carol@example.com", password_hash="hashed")
        session.add_all([role, tenant, user])
        await session.flush()

        session.add(
            Membership(
                tenant_id=tenant.id,
                user_id=user.id,
                role_id=role.id,
                status=MembershipStatus.active,
            )
        )
        await session.commit()

        session.add(
            Membership(
                tenant_id=tenant.id,
                user_id=user.id,
                role_id=role.id,
                status=MembershipStatus.active,
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_role_permission_relationships(db_session):
    async with db_session() as session:
        role = Role(tenant_id=None, name="editor", is_system=True)
        permission = Permission(
            name="doc:edit", resource="doc", action="edit", description="Edit docs"
        )
        session.add_all([role, permission])
        await session.flush()

        session.add(RolePermission(role_id=role.id, permission_id=permission.id))
        await session.commit()

        await session.refresh(role, attribute_names=["role_permissions"])
        assert len(role.role_permissions) == 1
        assert role.role_permissions[0].permission_id == permission.id


async def test_invitation_creation(db_session):
    async with db_session() as session:
        role = Role(tenant_id=None, name="invite-role", is_system=True)
        tenant = Tenant(name="Acme", slug="acme-invite", status=TenantStatus.active)
        session.add_all([role, tenant])
        await session.flush()

        invitation = Invitation(
            tenant_id=tenant.id,
            email="invitee@example.com",
            role_id=role.id,
            token_hash="hashed-token",
            expires_at=datetime.now(UTC) + timedelta(days=7),
            status=InvitationStatus.pending,
        )
        session.add(invitation)
        await session.commit()
        await session.refresh(invitation)

        assert invitation.id is not None
        assert invitation.status == InvitationStatus.pending


async def test_refresh_token_storage(db_session):
    async with db_session() as session:
        user = User(email="dave@example.com", password_hash="hashed")
        session.add(user)
        await session.flush()

        token = RefreshToken(
            user_id=user.id,
            token_hash="hashed-refresh-token",
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )
        session.add(token)
        await session.commit()
        await session.refresh(token)

        assert token.id is not None
        assert token.revoked_at is None


async def test_audit_log_creation(db_session):
    async with db_session() as session:
        tenant = Tenant(name="Acme", slug="acme-audit", status=TenantStatus.active)
        user = User(email="erin@example.com", password_hash="hashed")
        session.add_all([tenant, user])
        await session.flush()

        log = AuditLog(
            tenant_id=tenant.id,
            user_id=user.id,
            action="workflow.create",
            resource_type="workflow",
            resource_id=str(uuid.uuid4()),
            audit_metadata={"name": "Test Workflow"},
            ip_address="127.0.0.1",
        )
        session.add(log)
        await session.commit()
        await session.refresh(log)

        assert log.id is not None
        assert log.audit_metadata["name"] == "Test Workflow"


async def test_platform_level_audit_log_allows_null_tenant(db_session):
    async with db_session() as session:
        log = AuditLog(
            tenant_id=None,
            user_id=None,
            action="platform.maintenance",
            resource_type="platform",
        )
        session.add(log)
        await session.commit()
        await session.refresh(log)

        assert log.tenant_id is None


async def test_membership_foreign_key_violation(db_session):
    async with db_session() as session:
        session.add(
            Membership(
                tenant_id=uuid.uuid4(),
                user_id=uuid.uuid4(),
                role_id=uuid.uuid4(),
                status=MembershipStatus.active,
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
