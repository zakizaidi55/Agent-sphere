"""Tests for `/api/v1/organizations/*`: creation (transactional, grants
owner), listing/getting a user's own organizations with membership
verification, and the switch-confirmation endpoint."""

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def org_client(db_session) -> AsyncClient:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _register_and_login(client: AsyncClient, email: str) -> str:
    await client.post(
        "/api/v1/auth/register", json={"email": email, "password": "correct-horse-9"}
    )
    login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "correct-horse-9"}
    )
    return login.json()["access_token"]


async def test_create_organization_grants_owner_membership(org_client):
    token = await _register_and_login(org_client, "org-owner@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    response = await org_client.post(
        "/api/v1/organizations",
        json={"name": "Acme Inc", "slug": "acme-inc"},
        headers=headers,
    )
    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Acme Inc"
    assert body["slug"] == "acme-inc"
    assert body["role"] == "owner"

    me = await org_client.get("/api/v1/auth/me", headers=headers)
    memberships = me.json()["memberships"]
    assert len(memberships) == 1
    assert memberships[0]["tenantSlug"] == "acme-inc"
    assert memberships[0]["roleName"] == "owner"


async def test_create_organization_duplicate_slug_rejected(org_client):
    token = await _register_and_login(org_client, "dup-org@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"name": "Dup Co", "slug": "dup-co"}

    first = await org_client.post("/api/v1/organizations", json=payload, headers=headers)
    assert first.status_code == 201

    second = await org_client.post("/api/v1/organizations", json=payload, headers=headers)
    assert second.status_code == 409


async def test_list_organizations_returns_only_own_memberships(org_client):
    token_a = await _register_and_login(org_client, "user-a@example.com")
    token_b = await _register_and_login(org_client, "user-b@example.com")

    await org_client.post(
        "/api/v1/organizations",
        json={"name": "A Org", "slug": "a-org"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    await org_client.post(
        "/api/v1/organizations",
        json={"name": "B Org", "slug": "b-org"},
        headers={"Authorization": f"Bearer {token_b}"},
    )

    response = await org_client.get(
        "/api/v1/organizations", headers={"Authorization": f"Bearer {token_a}"}
    )
    assert response.status_code == 200
    slugs = [org["slug"] for org in response.json()]
    assert slugs == ["a-org"]


async def test_get_organization_not_a_member_returns_404(org_client):
    token_a = await _register_and_login(org_client, "member-a@example.com")
    token_b = await _register_and_login(org_client, "member-b@example.com")

    created = await org_client.post(
        "/api/v1/organizations",
        json={"name": "Private Org", "slug": "private-org"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    org_id = created.json()["id"]

    response = await org_client.get(
        f"/api/v1/organizations/{org_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert response.status_code == 404


async def test_switch_organization_requires_membership(org_client):
    token = await _register_and_login(org_client, "switch-user@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    created = await org_client.post(
        "/api/v1/organizations",
        json={"name": "Switch Org", "slug": "switch-org"},
        headers=headers,
    )
    org_id = created.json()["id"]

    response = await org_client.post(
        f"/api/v1/organizations/{org_id}/switch", headers=headers
    )
    assert response.status_code == 200
    assert response.json()["organization"]["slug"] == "switch-org"


async def test_organizations_endpoints_require_authentication(org_client):
    response = await org_client.get("/api/v1/organizations")
    assert response.status_code == 401
