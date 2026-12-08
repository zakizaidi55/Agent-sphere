"""Tests for the `/api/v1/auth/*` endpoints: registration, login, token
refresh (including rotation + reuse detection), logout, and `/me`.

These go through the real ASGI app against the admin-role test database
(`db_session` fixture) via httpx's ASGITransport -- no `get_tenant_context`
override, since these endpoints don't require tenant context.
"""

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def auth_client(db_session) -> AsyncClient:
    # `db_session` already installs the `get_db` dependency override
    # pointing at a clean, fully-migrated test database.
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def test_register_success(auth_client):
    response = await auth_client.post(
        "/api/v1/auth/register",
        json={
            "email": "new-user@example.com",
            "password": "correct-horse-9",
            "first_name": "New",
            "last_name": "User",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "new-user@example.com"
    assert body["isActive"] is True
    assert body["isVerified"] is False
    assert "password" not in body
    assert "passwordHash" not in body


async def test_register_duplicate_email_rejected(auth_client):
    payload = {"email": "dupe@example.com", "password": "correct-horse-9"}
    first = await auth_client.post("/api/v1/auth/register", json=payload)
    assert first.status_code == 201

    second = await auth_client.post("/api/v1/auth/register", json=payload)
    assert second.status_code == 409


async def test_register_weak_password_rejected(auth_client):
    response = await auth_client.post(
        "/api/v1/auth/register",
        json={"email": "weak@example.com", "password": "allletters"},
    )
    assert response.status_code == 422


async def test_login_success_returns_token_pair(auth_client):
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": "login-ok@example.com", "password": "correct-horse-9"},
    )

    response = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "login-ok@example.com", "password": "correct-horse-9"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["access_token"]
    assert body["refresh_token"]
    assert body["token_type"] == "bearer"
    assert "refresh_token" in response.cookies


async def test_login_wrong_password_generic_error(auth_client):
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": "login-bad@example.com", "password": "correct-horse-9"},
    )

    response = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "login-bad@example.com", "password": "totally-wrong-1"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


async def test_login_unknown_email_same_generic_error(auth_client):
    response = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "does-not-exist@example.com", "password": "whatever-123"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


async def test_me_requires_bearer_token(auth_client):
    response = await auth_client.get("/api/v1/auth/me")
    assert response.status_code == 401


async def test_me_returns_user_and_memberships(auth_client):
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": "me-user@example.com", "password": "correct-horse-9"},
    )
    login = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "me-user@example.com", "password": "correct-horse-9"},
    )
    access_token = login.json()["access_token"]

    response = await auth_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == "me-user@example.com"
    assert body["memberships"] == []


async def test_refresh_rotates_token(auth_client):
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": "refresh-user@example.com", "password": "correct-horse-9"},
    )
    login = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "refresh-user@example.com", "password": "correct-horse-9"},
    )
    old_refresh = login.json()["refresh_token"]

    refreshed = await auth_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": old_refresh}
    )
    assert refreshed.status_code == 200
    new_refresh = refreshed.json()["refresh_token"]
    assert new_refresh != old_refresh


async def test_refresh_reuse_detected_revokes_family(auth_client):
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": "reuse-user@example.com", "password": "correct-horse-9"},
    )
    login = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "reuse-user@example.com", "password": "correct-horse-9"},
    )
    original_refresh = login.json()["refresh_token"]

    first_rotation = await auth_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": original_refresh}
    )
    assert first_rotation.status_code == 200
    rotated_refresh = first_rotation.json()["refresh_token"]

    # Replay the ALREADY-ROTATED (now revoked) original token.
    replay = await auth_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": original_refresh}
    )
    assert replay.status_code == 401

    # The entire family (including the token issued by the first
    # legitimate rotation) must now be revoked too.
    blocked = await auth_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": rotated_refresh}
    )
    assert blocked.status_code == 401


async def test_refresh_with_invalid_token_rejected(auth_client):
    response = await auth_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": "not-a-real-token"}
    )
    assert response.status_code == 401


async def test_logout_revokes_refresh_token(auth_client):
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": "logout-user@example.com", "password": "correct-horse-9"},
    )
    login = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "logout-user@example.com", "password": "correct-horse-9"},
    )
    raw_refresh = login.json()["refresh_token"]

    logout_response = await auth_client.post(
        "/api/v1/auth/logout", json={"refresh_token": raw_refresh}
    )
    assert logout_response.status_code == 200

    reuse_after_logout = await auth_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": raw_refresh}
    )
    assert reuse_after_logout.status_code == 401


async def test_login_rate_limited_after_max_attempts(auth_client):
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": "rate-limited@example.com", "password": "correct-horse-9"},
    )

    last_status = None
    for _ in range(10):
        response = await auth_client.post(
            "/api/v1/auth/login",
            json={"email": "rate-limited@example.com", "password": "wrong-pass-1"},
        )
        last_status = response.status_code
    assert last_status == 429
