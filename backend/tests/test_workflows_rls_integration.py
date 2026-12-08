"""End-to-end integration test that exercises the *real* dependency chain
(JWT -> get_current_user -> get_tenant_context -> RLS-enforced queries)
against the restricted `agentsphere_app` role, instead of the simplified
`get_tenant_context` override used by test_workflows_api.py.

This specifically guards against regressions where a handler commits
mid-request and then issues a further RLS-protected read in the same
request -- since `set_config(..., true)` is transaction-local, an
intermediate commit silently clears tenant context and makes the just
written row invisible for the rest of the request.
"""

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models.identity import Membership, MembershipStatus, Role, Tenant, TenantStatus, User
from tests.conftest import APP_TEST_DATABASE_URL

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def real_rls_client(db_session) -> AsyncIterator[tuple[AsyncClient, str]]:
    # Seed a real tenant/user/membership using the admin (RLS-bypassing)
    # session, then swap `get_db` to the restricted app-role engine so the
    # app's own request handling is fully subject to RLS, exactly as it is
    # in production.
    async with db_session() as session:
        role_result = await session.execute(
            select(Role).where(Role.tenant_id.is_(None), Role.name == "owner")
        )
        role = role_result.scalar_one()
        tenant = Tenant(name="Real RLS Tenant", slug=f"real-rls-{uuid.uuid4().hex[:8]}", status=TenantStatus.active)
        user = User(email=f"real-rls-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", is_active=True)
        session.add_all([tenant, user])
        await session.flush()
        session.add(
            Membership(
                tenant_id=tenant.id, user_id=user.id, role_id=role.id, status=MembershipStatus.active
            )
        )
        await session.commit()
        user_id, user_email = user.id, user.email

    token = create_access_token(user_id=str(user_id), email=user_email)

    engine = create_async_engine(APP_TEST_DATABASE_URL)
    session_maker = async_sessionmaker(bind=engine, expire_on_commit=False)

    async def override_get_db() -> AsyncIterator:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    ) as ac:
        yield ac, token
    app.dependency_overrides.pop(get_db, None)
    await engine.dispose()


async def test_create_then_list_workflow_under_real_rls(real_rls_client):
    client, _token = real_rls_client

    create_response = await client.post("/api/v1/workflows", json={"name": "Real RLS Workflow"})
    assert create_response.status_code == 201
    workflow_id = create_response.json()["id"]

    get_response = await client.get(f"/api/v1/workflows/{workflow_id}")
    assert get_response.status_code == 200
    assert get_response.json()["name"] == "Real RLS Workflow"

    list_response = await client.get("/api/v1/workflows")
    assert list_response.status_code == 200
    assert any(w["id"] == workflow_id for w in list_response.json())


async def test_update_draft_then_get_under_real_rls(real_rls_client):
    client, _token = real_rls_client

    created = (
        await client.post("/api/v1/workflows", json={"name": "Draft RLS Workflow"})
    ).json()

    update_response = await client.put(
        f"/api/v1/workflows/{created['id']}/draft",
        json={
            "name": "Updated Under RLS",
            "definition": {"schemaVersion": 1, "nodes": [], "edges": [], "variables": {}},
        },
    )
    assert update_response.status_code == 200
    assert update_response.json()["name"] == "Updated Under RLS"

    get_response = await client.get(f"/api/v1/workflows/{created['id']}")
    assert get_response.status_code == 200
    assert get_response.json()["name"] == "Updated Under RLS"
