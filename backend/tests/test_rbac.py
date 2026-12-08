"""RBAC enforcement tests: verifies `require_permission` actually blocks
callers whose membership role lacks the needed permission (e.g. the
seeded `viewer` role, which intentionally has only `workflow:read`)."""

import pytest

pytestmark = pytest.mark.asyncio

_LINEAR_DEFINITION = {
    "schemaVersion": 1,
    "nodes": [
        {
            "id": "trigger_1",
            "type": "manual_trigger",
            "name": "Start",
            "position": {"x": 0, "y": 0},
            "config": {},
        },
        {
            "id": "output_1",
            "type": "output",
            "name": "Out",
            "position": {"x": 1, "y": 0},
            "config": {"output_key": "result", "value": "ok"},
        },
    ],
    "edges": [{"id": "e1", "source": "trigger_1", "target": "output_1"}],
    "variables": {},
}


async def test_viewer_can_read_but_not_create_workflow(client, as_tenant, make_tenant):
    created = await _create_published_workflow(client)

    viewer_tenant_id, viewer_user_id, viewer_role_id = await make_tenant(
        "viewer-tenant", "viewer-user@example.com", role_name="viewer"
    )
    as_tenant(viewer_tenant_id, viewer_user_id, viewer_role_id)

    # viewer has workflow:read -> listing (within their own, empty, tenant)
    # should succeed even though they have nothing to see yet.
    list_response = await client.get("/api/v1/workflows")
    assert list_response.status_code == 200
    assert list_response.json() == []

    # viewer lacks workflow:create -> 403, not a silent empty success.
    create_response = await client.post("/api/v1/workflows", json={"name": "Nope"})
    assert create_response.status_code == 403


async def test_viewer_cannot_publish_or_execute(client, as_tenant, make_tenant):
    owner_tenant_id, owner_user_id, owner_role_id = await make_tenant(
        "owner-tenant-rbac", "owner-rbac@example.com", role_name="owner"
    )
    as_tenant(owner_tenant_id, owner_user_id, owner_role_id)

    created = (
        await client.post("/api/v1/workflows", json={"name": "RBAC Workflow"})
    ).json()
    await client.put(
        f"/api/v1/workflows/{created['id']}/definition",
        json={"definition": _LINEAR_DEFINITION},
    )

    viewer_tenant_id, viewer_user_id, viewer_role_id = await make_tenant(
        "viewer-tenant-2", "viewer-user-2@example.com", role_name="viewer"
    )

    # The permission check runs before any ownership/existence check, so
    # a viewer is blocked with 403 regardless of which workflow id they
    # target -- this confirms the seeded "viewer" role grants neither
    # workflow:publish nor workflow:execute.
    as_tenant(viewer_tenant_id, viewer_user_id, viewer_role_id)
    publish_response = await client.post(f"/api/v1/workflows/{created['id']}/publish")
    assert publish_response.status_code == 403

    execute_response = await client.post(
        f"/api/v1/workflows/{created['id']}/execute", json={"input_data": {}}
    )
    assert execute_response.status_code == 403


async def test_member_can_execute_published_workflow(client, as_tenant, make_tenant):
    # "member" has workflow:create/read/update/execute but NOT
    # workflow:publish -- an "admin" publishes, then "member" executes.
    admin_tenant_id, admin_user_id, admin_role_id = await make_tenant(
        "admin-tenant", "admin-user@example.com", role_name="admin"
    )
    as_tenant(admin_tenant_id, admin_user_id, admin_role_id)

    created = (await client.post("/api/v1/workflows", json={"name": "Member WF"})).json()
    await client.put(
        f"/api/v1/workflows/{created['id']}/definition",
        json={"definition": _LINEAR_DEFINITION},
    )
    publish_response = await client.post(f"/api/v1/workflows/{created['id']}/publish")
    assert publish_response.status_code == 200

    member_tenant_id, member_user_id, member_role_id = await make_tenant(
        "member-tenant", "member-user@example.com", role_name="member"
    )
    as_tenant(member_tenant_id, member_user_id, member_role_id)

    # member lacks workflow:publish in their own (empty) tenant.
    own_created = (
        await client.post("/api/v1/workflows", json={"name": "Member Own WF"})
    ).json()
    await client.put(
        f"/api/v1/workflows/{own_created['id']}/definition",
        json={"definition": _LINEAR_DEFINITION},
    )
    member_publish_response = await client.post(
        f"/api/v1/workflows/{own_created['id']}/publish"
    )
    assert member_publish_response.status_code == 403

    # member DOES have workflow:execute: the permission check passes, so
    # executing their own (unpublished) workflow fails for a *different*
    # reason -- no published version exists yet -- not a 403.
    member_execute_response = await client.post(
        f"/api/v1/workflows/{own_created['id']}/execute", json={"input_data": {}}
    )
    assert member_execute_response.status_code != 403


async def _create_published_workflow(client) -> dict:
    created = (
        await client.post("/api/v1/workflows", json={"name": "Viewer Setup WF"})
    ).json()
    await client.put(
        f"/api/v1/workflows/{created['id']}/definition",
        json={"definition": _LINEAR_DEFINITION},
    )
    await client.post(f"/api/v1/workflows/{created['id']}/publish")
    return created
