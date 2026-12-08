"""Tests for Milestone 4.1: membership management (list, invite, accept,
role change, suspend/reactivate, remove, last-owner protection, duplicate
prevention, expiry/invalid tokens, and cross-tenant isolation)."""

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def members_client(db_session) -> AsyncClient:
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


async def _create_org(client: AsyncClient, token: str, slug: str) -> str:
    response = await client.post(
        "/api/v1/organizations",
        json={"name": slug, "slug": slug},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201
    return response.json()["id"]


async def test_list_members_includes_owner(members_client):
    token = await _register_and_login(members_client, "owner1@example.com")
    org_id = await _create_org(members_client, token, "org-list")

    response = await members_client.get(
        f"/api/v1/organizations/{org_id}/members",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    members = response.json()
    assert len(members) == 1
    assert members[0]["email"] == "owner1@example.com"
    assert members[0]["roleName"] == "owner"


async def test_invite_and_accept_flow(members_client):
    owner_token = await _register_and_login(members_client, "owner2@example.com")
    org_id = await _create_org(members_client, owner_token, "org-invite")

    invite_response = await members_client.post(
        f"/api/v1/organizations/{org_id}/members/invitations",
        json={"email": "invitee@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert invite_response.status_code == 201
    raw_token = invite_response.json()["token"]

    invitee_token = await _register_and_login(members_client, "invitee@example.com")
    accept_response = await members_client.post(
        "/api/v1/invitations/accept",
        json={"token": raw_token},
        headers={"Authorization": f"Bearer {invitee_token}"},
    )
    assert accept_response.status_code == 200
    assert accept_response.json()["roleName"] == "member"

    members = (
        await members_client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
    ).json()
    assert len(members) == 2


async def test_invite_requires_permission(members_client):
    owner_token = await _register_and_login(members_client, "owner3@example.com")
    org_id = await _create_org(members_client, owner_token, "org-noperm")

    invite_response = await members_client.post(
        f"/api/v1/organizations/{org_id}/members/invitations",
        json={"email": "invitee2@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    raw_token = invite_response.json()["token"]
    invitee_token = await _register_and_login(members_client, "invitee2@example.com")
    await members_client.post(
        "/api/v1/invitations/accept",
        json={"token": raw_token},
        headers={"Authorization": f"Bearer {invitee_token}"},
    )

    # The now-member ("member" role) lacks tenant:manage_members.
    forbidden = await members_client.post(
        f"/api/v1/organizations/{org_id}/members/invitations",
        json={"email": "someone-else@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {invitee_token}"},
    )
    assert forbidden.status_code == 403


async def test_invite_already_a_member_rejected(members_client):
    owner_token = await _register_and_login(members_client, "owner4@example.com")
    org_id = await _create_org(members_client, owner_token, "org-dup-member")

    duplicate = await members_client.post(
        f"/api/v1/organizations/{org_id}/members/invitations",
        json={"email": "owner4@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert duplicate.status_code == 409


async def test_invite_duplicate_pending_rejected(members_client):
    owner_token = await _register_and_login(members_client, "owner5@example.com")
    org_id = await _create_org(members_client, owner_token, "org-dup-invite")

    first = await members_client.post(
        f"/api/v1/organizations/{org_id}/members/invitations",
        json={"email": "pending@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert first.status_code == 201

    second = await members_client.post(
        f"/api/v1/organizations/{org_id}/members/invitations",
        json={"email": "pending@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert second.status_code == 409


async def test_invalid_invitation_token_rejected(members_client):
    token = await _register_and_login(members_client, "random-user@example.com")
    response = await members_client.post(
        "/api/v1/invitations/accept",
        json={"token": "not-a-real-token"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 400


async def test_expired_invitation_token_rejected(members_client, db_session):
    import uuid as uuid_mod
    from datetime import UTC, datetime, timedelta

    from app.core.security import generate_invitation_token
    from app.models.identity import Invitation, InvitationStatus, Role

    owner_token = await _register_and_login(members_client, "owner6@example.com")
    org_id = await _create_org(members_client, owner_token, "org-expired")

    raw_token, token_hash = generate_invitation_token()
    async with db_session() as session:
        from sqlalchemy import select

        role = (
            await session.execute(
                select(Role).where(Role.tenant_id.is_(None), Role.name == "member")
            )
        ).scalar_one()
        session.add(
            Invitation(
                tenant_id=uuid_mod.UUID(org_id),
                email="late@example.com",
                role_id=role.id,
                token_hash=token_hash,
                expires_at=datetime.now(UTC) - timedelta(days=1),
                status=InvitationStatus.pending,
            )
        )
        await session.commit()

    late_token = await _register_and_login(members_client, "late@example.com")
    response = await members_client.post(
        "/api/v1/invitations/accept",
        json={"token": raw_token},
        headers={"Authorization": f"Bearer {late_token}"},
    )
    assert response.status_code == 400


async def test_role_change_and_unauthorized_escalation(members_client):
    owner_token = await _register_and_login(members_client, "owner7@example.com")
    org_id = await _create_org(members_client, owner_token, "org-role-change")

    invite = await members_client.post(
        f"/api/v1/organizations/{org_id}/members/invitations",
        json={"email": "promote-me@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    raw_token = invite.json()["token"]
    member_token = await _register_and_login(members_client, "promote-me@example.com")
    accept = await members_client.post(
        "/api/v1/invitations/accept",
        json={"token": raw_token},
        headers={"Authorization": f"Bearer {member_token}"},
    )
    membership_id = accept.json()["id"]

    # The member cannot escalate their own role (lacks tenant:manage_roles).
    escalation = await members_client.patch(
        f"/api/v1/organizations/{org_id}/members/{membership_id}/role",
        json={"role_name": "owner"},
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert escalation.status_code == 403

    # The owner CAN promote them to admin.
    promote = await members_client.patch(
        f"/api/v1/organizations/{org_id}/members/{membership_id}/role",
        json={"role_name": "admin"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert promote.status_code == 200
    assert promote.json()["roleName"] == "admin"


async def test_suspend_and_remove_member(members_client):
    owner_token = await _register_and_login(members_client, "owner8@example.com")
    org_id = await _create_org(members_client, owner_token, "org-suspend")

    invite = await members_client.post(
        f"/api/v1/organizations/{org_id}/members/invitations",
        json={"email": "suspend-me@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    raw_token = invite.json()["token"]
    member_token = await _register_and_login(members_client, "suspend-me@example.com")
    accept = await members_client.post(
        "/api/v1/invitations/accept",
        json={"token": raw_token},
        headers={"Authorization": f"Bearer {member_token}"},
    )
    membership_id = accept.json()["id"]

    suspend = await members_client.patch(
        f"/api/v1/organizations/{org_id}/members/{membership_id}/status",
        json={"status": "suspended"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert suspend.status_code == 200
    assert suspend.json()["status"] == "suspended"

    reactivate = await members_client.patch(
        f"/api/v1/organizations/{org_id}/members/{membership_id}/status",
        json={"status": "active"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert reactivate.status_code == 200
    assert reactivate.json()["status"] == "active"

    remove = await members_client.delete(
        f"/api/v1/organizations/{org_id}/members/{membership_id}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert remove.status_code == 204

    members = (
        await members_client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
    ).json()
    assert len(members) == 1


async def test_last_owner_cannot_be_demoted_suspended_or_removed(members_client):
    owner_token = await _register_and_login(members_client, "owner9@example.com")
    org_id = await _create_org(members_client, owner_token, "org-last-owner")

    members = (
        await members_client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
    ).json()
    owner_membership_id = members[0]["id"]

    demote = await members_client.patch(
        f"/api/v1/organizations/{org_id}/members/{owner_membership_id}/role",
        json={"role_name": "admin"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert demote.status_code == 409

    suspend = await members_client.patch(
        f"/api/v1/organizations/{org_id}/members/{owner_membership_id}/status",
        json={"status": "suspended"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert suspend.status_code == 409

    remove = await members_client.delete(
        f"/api/v1/organizations/{org_id}/members/{owner_membership_id}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert remove.status_code == 409


async def test_cross_tenant_membership_access_denied(members_client):
    owner_a_token = await _register_and_login(members_client, "owner-a@example.com")
    org_a_id = await _create_org(members_client, owner_a_token, "org-a-members")

    owner_b_token = await _register_and_login(members_client, "owner-b@example.com")
    await _create_org(members_client, owner_b_token, "org-b-members")

    # owner-b has no membership in org-a at all.
    response = await members_client.get(
        f"/api/v1/organizations/{org_a_id}/members",
        headers={"Authorization": f"Bearer {owner_b_token}"},
    )
    assert response.status_code == 404

    invite_attempt = await members_client.post(
        f"/api/v1/organizations/{org_a_id}/members/invitations",
        json={"email": "intruder-invite@example.com", "role_name": "member"},
        headers={"Authorization": f"Bearer {owner_b_token}"},
    )
    assert invite_attempt.status_code == 404
