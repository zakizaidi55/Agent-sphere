"""Idempotent database seed script.

Seeds the platform permission catalog, default platform/tenant role
templates, role-permission mappings, and (development only) a dev tenant,
dev user, and membership so the `/api/v1/auth/dev-token` endpoint has
something to authenticate against.

Safe to run multiple times: every insert is an `ON CONFLICT DO NOTHING`
keyed on each table's natural unique constraint, so re-running this script
against an already-seeded database is a no-op.

Usage:
    python -m app.db.seed
"""

import asyncio
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import AdminSessionLocal
from app.core.security import hash_password
from app.models.identity import (
    MembershipStatus,
    Permission,
    Role,
    RolePermission,
    Tenant,
    TenantStatus,
    User,
)
from app.models.identity import Membership as MembershipModel

settings = get_settings()

# (name, resource, action, description)
PLATFORM_PERMISSIONS: list[tuple[str, str, str, str]] = [
    ("workflow:create", "workflow", "create", "Create new workflows"),
    ("workflow:read", "workflow", "read", "View workflows"),
    ("workflow:update", "workflow", "update", "Edit workflow drafts"),
    ("workflow:delete", "workflow", "delete", "Delete workflows"),
    ("workflow:publish", "workflow", "publish", "Publish a workflow version"),
    (
        "workflow:execute",
        "workflow",
        "execute",
        "Execute a published workflow",
    ),
    ("trigger:read", "trigger", "read", "View schedules, webhooks and event triggers"),
    ("trigger:create", "trigger", "create", "Create triggers"),
    ("trigger:update", "trigger", "update", "Edit, enable/disable, pause/resume triggers"),
    ("trigger:delete", "trigger", "delete", "Delete triggers"),
    ("trigger:rotate_secret", "trigger", "rotate_secret", "Rotate webhook secrets"),
    ("approval:read", "approval", "read", "View the approval inbox, requests assigned to you, and notifications"),
    ("approval:decide", "approval", "decide", "Approve or reject requests you are assigned to"),
    ("approval:manage", "approval", "manage", "View all approval requests and cancel any request"),
    ("workspace:read", "workspace", "read", "View workspace details, plan and quota status"),
    ("workspace:manage", "workspace", "manage", "Edit workspace settings and manage invitations"),
    ("workspace:delete", "workspace", "delete", "Deactivate or delete the workspace"),
    ("workspace:transfer", "workspace", "transfer", "Transfer workspace ownership"),
    ("billing:manage", "billing", "manage", "Change the workspace subscription plan"),
    ("usage:read", "usage", "read", "View usage, history and quota status"),
    ("audit:read", "audit", "read", "View the workspace audit log"),
    ("platform:manage_plans", "platform", "manage_plans", "Edit plan definitions, assign plans and quota overrides to any workspace"),
    ("tool:read", "tool", "read", "Browse the tool catalog and tool execution history"),
    ("tool:execute", "tool", "execute", "Allow agents run by this user to execute tools"),
    ("tool:manage", "tool", "manage", "Run tools directly for testing"),
    ("integration:read", "integration", "read", "View integration connections"),
    ("integration:manage", "integration", "manage", "Connect, rotate, test and revoke integrations"),
    ("knowledge:read", "knowledge", "read", "View knowledge bases, documents and test retrieval"),
    ("knowledge:write", "knowledge", "write", "Create/edit knowledge bases and upload or reprocess documents"),
    ("knowledge:delete", "knowledge", "delete", "Delete knowledge bases"),
    ("agent:create", "agent", "create", "Create new AI agents"),
    ("agent:read", "agent", "read", "View AI agents and versions"),
    ("agent:update", "agent", "update", "Edit AI agent drafts"),
    ("agent:delete", "agent", "delete", "Delete or archive AI agents"),
    ("agent:publish", "agent", "publish", "Publish an immutable agent version"),
    ("agent:test", "agent", "test", "Run test executions for AI agents"),
    ("agent:execute", "agent", "execute", "Execute AI agents from workflows"),
    ("tenant:manage_members", "tenant", "manage_members", "Invite/remove tenant members"),
    ("tenant:manage_roles", "tenant", "manage_roles", "Assign roles within a tenant"),
    ("tenant:manage_settings", "tenant", "manage_settings", "Edit tenant settings"),
    ("platform:manage_tenants", "platform", "manage_tenants", "Manage all tenants"),
]

# (name, description, permission_names)
PLATFORM_ROLES: list[tuple[str, str, list[str]]] = [
    (
        "platform_admin",
        "Full platform access across all tenants",
        [p[0] for p in PLATFORM_PERMISSIONS],
    ),
]

# (name, description, permission_names) — default tenant role templates,
# shared (tenant_id IS NULL) until per-tenant role customization lands.
DEFAULT_TENANT_ROLES: list[tuple[str, str, list[str]]] = [
    (
        "owner",
        "Full control over a tenant's workflows, members, and settings",
        [
            "workflow:create",
            "workflow:read",
            "workflow:update",
            "workflow:delete",
            "workflow:publish",
            "workflow:execute",
            "tool:read",
            "tool:execute",
            "tool:manage",
            "integration:read",
            "integration:manage",
            "knowledge:read",
            "knowledge:write",
            "knowledge:delete",
            "workspace:read",
            "workspace:manage",
            "workspace:delete",
            "workspace:transfer",
            "billing:manage",
            "usage:read",
            "audit:read",
            "approval:read",
            "approval:decide",
            "approval:manage",
            "trigger:read",
            "trigger:create",
            "trigger:update",
            "trigger:delete",
            "trigger:rotate_secret",
            "agent:create",
            "agent:read",
            "agent:update",
            "agent:delete",
            "agent:publish",
            "agent:test",
            "agent:execute",
            "tenant:manage_members",
            "tenant:manage_roles",
            "tenant:manage_settings",
        ],
    ),
    (
        "admin",
        "Manage workflows and members within a tenant",
        [
            "workflow:create",
            "workflow:read",
            "workflow:update",
            "workflow:delete",
            "workflow:publish",
            "workflow:execute",
            "tool:read",
            "tool:execute",
            "tool:manage",
            "integration:read",
            "integration:manage",
            "knowledge:read",
            "knowledge:write",
            "knowledge:delete",
            "workspace:read",
            "workspace:manage",
            "usage:read",
            "audit:read",
            "approval:read",
            "approval:decide",
            "approval:manage",
            "trigger:read",
            "trigger:create",
            "trigger:update",
            "trigger:delete",
            "trigger:rotate_secret",
            "agent:create",
            "agent:read",
            "agent:update",
            "agent:delete",
            "agent:publish",
            "agent:test",
            "agent:execute",
            "tenant:manage_members",
        ],
    ),
    (
        "member",
        "Create and edit workflows",
        [
            "workflow:create",
            "workflow:read",
            "workflow:update",
            "workflow:execute",
            "tool:read",
            "tool:execute",
            "integration:read",
            "knowledge:read",
            "knowledge:write",
            "workspace:read",
            "usage:read",
            "approval:read",
            "approval:decide",
            "trigger:read",
            "trigger:create",
            "trigger:update",
            "agent:create",
            "agent:read",
            "agent:update",
            "agent:test",
            "agent:execute",
        ],
    ),
    (
        "viewer",
        "Read-only access to workflows",
        ["workflow:read", "agent:read", "trigger:read", "tool:read", "knowledge:read", "workspace:read"],
    ),
]

DEV_TENANT_SLUG = "dev-tenant"
DEV_USER_EMAIL = "dev@agentsphere.local"
# Dev-only placeholder credential — never a real login path (no password
# auth endpoint exists yet); documented clearly to avoid ever being
# mistaken for a production secret.
DEV_USER_PASSWORD = "dev-only-password-not-for-prod"  # noqa: S105


async def _seed_permissions(session: AsyncSession) -> dict[str, Permission]:
    for name, resource, action, description in PLATFORM_PERMISSIONS:
        stmt = (
            pg_insert(Permission)
            .values(name=name, resource=resource, action=action, description=description)
            .on_conflict_do_nothing(index_elements=[Permission.name])
        )
        await session.execute(stmt)
    await session.flush()

    result = await session.execute(select(Permission))
    return {p.name: p for p in result.scalars().all()}


async def _seed_roles(
    session: AsyncSession,
    permissions_by_name: dict[str, Permission],
    role_defs: list[tuple[str, str, list[str]]],
) -> None:
    for name, description, permission_names in role_defs:
        stmt = (
            pg_insert(Role)
            .values(
                tenant_id=None,
                name=name,
                description=description,
                is_system=True,
            )
            .on_conflict_do_nothing(
                index_elements=["name"], index_where=Role.tenant_id.is_(None)
            )
        )
        await session.execute(stmt)
    await session.flush()

    result = await session.execute(select(Role).where(Role.tenant_id.is_(None)))
    roles_by_name = {r.name: r for r in result.scalars().all()}

    for name, _description, permission_names in role_defs:
        role = roles_by_name[name]
        for perm_name in permission_names:
            permission = permissions_by_name[perm_name]
            stmt = (
                pg_insert(RolePermission)
                .values(role_id=role.id, permission_id=permission.id)
                .on_conflict_do_nothing(
                    index_elements=[RolePermission.role_id, RolePermission.permission_id]
                )
            )
            await session.execute(stmt)


async def _seed_dev_tenant_and_user(session: AsyncSession) -> None:
    if settings.environment != "development":
        return

    tenant_stmt = (
        pg_insert(Tenant)
        .values(
            name="Dev Tenant",
            slug=DEV_TENANT_SLUG,
            description="Local development tenant seeded by app/db/seed.py",
            status=TenantStatus.active,
        )
        .on_conflict_do_nothing(index_elements=[Tenant.slug])
    )
    await session.execute(tenant_stmt)

    user_stmt = (
        pg_insert(User)
        .values(
            email=DEV_USER_EMAIL,
            password_hash=hash_password(DEV_USER_PASSWORD),
            first_name="Dev",
            last_name="User",
            is_active=True,
            is_verified=True,
        )
        .on_conflict_do_nothing(index_elements=[User.email])
    )
    await session.execute(user_stmt)
    await session.flush()

    tenant = (
        await session.execute(select(Tenant).where(Tenant.slug == DEV_TENANT_SLUG))
    ).scalar_one()
    user = (
        await session.execute(select(User).where(User.email == DEV_USER_EMAIL))
    ).scalar_one()
    owner_role = (
        await session.execute(
            select(Role).where(Role.tenant_id.is_(None), Role.name == "owner")
        )
    ).scalar_one()

    membership_stmt = (
        pg_insert(MembershipModel)
        .values(
            tenant_id=tenant.id,
            user_id=user.id,
            role_id=owner_role.id,
            status=MembershipStatus.active,
            joined_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(
            index_elements=[MembershipModel.user_id, MembershipModel.tenant_id]
        )
    )
    await session.execute(membership_stmt)


async def seed_permissions_and_roles(session: AsyncSession) -> None:
    """Seeds only the permission catalog + platform/tenant role templates
    (no dev tenant/user/membership). Shared by `seed()` and by
    `tests/conftest.py`, so tests exercise the exact same role/permission
    data as development and production -- never a hand-rolled test-only
    substitute."""
    permissions_by_name = await _seed_permissions(session)
    await _seed_roles(session, permissions_by_name, PLATFORM_ROLES)
    await _seed_roles(session, permissions_by_name, DEFAULT_TENANT_ROLES)


async def seed() -> None:
    async with AdminSessionLocal() as session:
        await seed_permissions_and_roles(session)
        await _seed_dev_tenant_and_user(session)
        await session.commit()
    print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(seed())
