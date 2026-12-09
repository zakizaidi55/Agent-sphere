import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import patch

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import get_db
from app.core.rate_limit import reset_rate_limits
from app.core.webhook_rate_limit import reset_webhook_rate_limits
from app.core.tenant_context import TenantContext, get_tenant_context
from app.db.seed import seed_permissions_and_roles
from app.main import app
from app.models.identity import (
    Membership,
    MembershipStatus,
    Role,
    Tenant,
    TenantStatus,
    User,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]

ADMIN_TEST_DATABASE_URL = (
    "postgresql+asyncpg://agentsphere:agentsphere@localhost:5432/agentsphere_test"
)
APP_TEST_DATABASE_URL = (
    "postgresql+asyncpg://agentsphere_app:agentsphere_app@localhost:5432/agentsphere_test"
)
_ADMIN_SERVER_URL = "postgresql+asyncpg://agentsphere:agentsphere@localhost:5432/agentsphere"


@pytest.fixture(autouse=True)
def _reset_rate_limit_state():
    """The in-process rate limiter keeps module-level state, so without
    this it would leak between tests (e.g. a login test tripping the
    429 threshold for an unrelated later test)."""
    reset_rate_limits()
    reset_webhook_rate_limits()
    # Tests must never depend on (or pollute) a shared Redis for rate limits.
    os.environ["WEBHOOK_RATE_LIMIT_BACKEND"] = "memory"
    get_settings.cache_clear()
    yield
    os.environ.pop("WEBHOOK_RATE_LIMIT_BACKEND", None)
    get_settings.cache_clear()
    reset_rate_limits()
    reset_webhook_rate_limits()


async def _ensure_test_database() -> None:
    admin_engine = create_async_engine(_ADMIN_SERVER_URL, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = await conn.exec_driver_sql(
            "SELECT 1 FROM pg_database WHERE datname = 'agentsphere_test'"
        )
        if exists.first() is None:
            await conn.exec_driver_sql("CREATE DATABASE agentsphere_test")
    await admin_engine.dispose()


async def _reset_schema() -> None:
    """Drop and recreate the `public` schema so every test run starts from
    a clean slate, then replay the real Alembic migrations (not
    `Base.metadata.create_all`) so tests exercise the same DDL --
    including RLS policies and the `agentsphere_app` role -- used in
    production."""
    engine = create_async_engine(ADMIN_TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()

    os.environ["DATABASE_URL"] = ADMIN_TEST_DATABASE_URL
    get_settings.cache_clear()
    try:
        cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        # `alembic.command.upgrade` runs its own `asyncio.run(...)`
        # internally (see alembic/env.py); since this fixture already
        # runs inside pytest-asyncio's event loop, it must be dispatched
        # to a worker thread rather than called directly.
        await asyncio.to_thread(command.upgrade, cfg, "head")
    finally:
        os.environ.pop("DATABASE_URL", None)
        get_settings.cache_clear()


@pytest_asyncio.fixture
async def db_session():
    """Admin-role session/engine for the test database. Bypasses RLS
    (the admin role is a superuser) -- used by functional API tests that
    aren't specifically exercising row-level security."""
    await _ensure_test_database()
    await _reset_schema()

    engine = create_async_engine(ADMIN_TEST_DATABASE_URL)
    session_maker = async_sessionmaker(bind=engine, expire_on_commit=False)

    # Seed the real permission catalog + role templates so tests exercise
    # the same RBAC data (and `require_permission` checks) as production,
    # instead of ad-hoc test-only roles with no permissions.
    async with session_maker() as session:
        await seed_permissions_and_roles(session)
        await session.commit()

    async def override_get_db() -> AsyncIterator:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    # Event dispatch / scheduler open their own sessions (outside request
    # scope); point them at the test database too.
    with (
        patch("app.services.event_dispatch.AsyncSessionLocal", new=session_maker),
        patch("app.services.trigger_scheduler.AdminSessionLocal", new=session_maker),
        patch("app.services.approval_service.AdminSessionLocal", new=session_maker),
        patch("app.services.notifications.AdminSessionLocal", new=session_maker),
        patch("app.billing.quota.AsyncSessionLocal", new=session_maker),
        patch("app.billing.quota.AdminSessionLocal", new=session_maker),
        patch("app.api.v1.billing.AdminSessionLocal", new=session_maker),
    ):
        yield session_maker
    app.dependency_overrides.pop(get_db, None)
    await engine.dispose()


@pytest_asyncio.fixture
async def app_role_sessionmaker(db_session):
    """Session/engine bound to the restricted, RLS-enforced
    `agentsphere_app` role against the test database -- for tests that
    must verify RLS using the actual application role, not the admin
    superuser."""
    engine = create_async_engine(APP_TEST_DATABASE_URL)
    session_maker = async_sessionmaker(bind=engine, expire_on_commit=False)
    yield session_maker
    await engine.dispose()


async def _create_tenant_user_membership(
    session_maker, tenant_slug: str, user_email: str, role_name: str = "owner"
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Creates a tenant + user + membership using a REAL seeded role
    template (see `app.db.seed.DEFAULT_TENANT_ROLES`), so permission
    checks via `require_permission` behave exactly as they do in
    production. Defaults to "owner" (full permissions) so existing tests
    that don't care about RBAC keep passing; pass e.g. role_name="viewer"
    for tests that specifically exercise permission denial."""
    async with session_maker() as session:
        role_result = await session.execute(
            select(Role).where(Role.tenant_id.is_(None), Role.name == role_name)
        )
        role = role_result.scalar_one_or_none()
        if role is None:
            raise RuntimeError(
                f"No seeded role template named {role_name!r}; "
                "did seed_permissions_and_roles() run?"
            )

        tenant = Tenant(name=tenant_slug, slug=tenant_slug, status=TenantStatus.active)
        user = User(
            email=user_email,
            password_hash="x",
            is_active=True,
            is_verified=True,
        )
        session.add_all([tenant, user])
        await session.flush()
        membership = Membership(
            tenant_id=tenant.id,
            user_id=user.id,
            role_id=role.id,
            status=MembershipStatus.active,
        )
        session.add(membership)
        await session.commit()
        return tenant.id, user.id, role.id


def _override_tenant_context(
    tenant_id: uuid.UUID, user_id: uuid.UUID, role_id: uuid.UUID
):
    def _dep() -> TenantContext:
        return TenantContext(
            user_id=user_id,
            tenant_id=tenant_id,
            role_id=role_id,
            membership_status=MembershipStatus.active,
        )

    return _dep


@pytest_asyncio.fixture
async def client(db_session) -> AsyncIterator[AsyncClient]:
    tenant_id, user_id, role_id = await _create_tenant_user_membership(
        db_session, "tenant-a", "tenant-a-user@example.com"
    )
    app.dependency_overrides[get_tenant_context] = _override_tenant_context(
        tenant_id, user_id, role_id
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.pop(get_tenant_context, None)


@pytest.fixture
def as_tenant(db_session):
    def _set(tenant_id: uuid.UUID, user_id: uuid.UUID, role_id: uuid.UUID):
        app.dependency_overrides[get_tenant_context] = _override_tenant_context(
            tenant_id, user_id, role_id
        )

    return _set


@pytest_asyncio.fixture
async def make_tenant(db_session):
    """Factory fixture: create an additional (tenant, user) pair sharing
    the same test database as the `client` fixture, for cross-tenant
    isolation tests."""

    async def _make(
        slug: str, email: str, role_name: str = "owner"
    ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        return await _create_tenant_user_membership(
            db_session, slug, email, role_name=role_name
        )

    return _make
