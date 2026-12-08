import pytest

pytestmark = pytest.mark.asyncio


async def _create_workflow(client, name="Test Workflow"):
    response = await client.post("/api/v1/workflows", json={"name": name})
    assert response.status_code == 201
    return response.json()


async def test_create_and_get_workflow(client):
    created = await _create_workflow(client)
    assert created["name"] == "Test Workflow"
    assert created["status"] == "draft"
    assert created["draft"]["definition"]["nodes"] == []

    response = await client.get(f"/api/v1/workflows/{created['id']}")
    assert response.status_code == 200
    assert response.json()["id"] == created["id"]


async def test_list_workflows(client):
    await _create_workflow(client, name="Workflow A")
    await _create_workflow(client, name="Workflow B")

    response = await client.get("/api/v1/workflows")
    assert response.status_code == 200
    names = {w["name"] for w in response.json()}
    assert names == {"Workflow A", "Workflow B"}


async def test_update_draft_persists_definition(client):
    created = await _create_workflow(client)
    definition = {
        "schemaVersion": 1,
        "nodes": [
            {
                "id": "node_1",
                "type": "manual_trigger",
                "name": "Start",
                "position": {"x": 0, "y": 0},
                "config": {},
                "inputMapping": {},
                "outputs": [{"key": "triggeredAt", "label": "Triggered At"}],
            }
        ],
        "edges": [],
        "variables": {},
    }
    response = await client.put(
        f"/api/v1/workflows/{created['id']}/draft",
        json={"name": "Renamed", "description": "desc", "definition": definition},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Renamed"
    assert len(body["draft"]["definition"]["nodes"]) == 1
    # Still version 1: milestone 1 mutates the draft in place.
    assert body["latestVersion"] == 1


async def test_delete_workflow(client):
    created = await _create_workflow(client)
    response = await client.delete(f"/api/v1/workflows/{created['id']}")
    assert response.status_code == 204

    response = await client.get(f"/api/v1/workflows/{created['id']}")
    assert response.status_code == 404


async def test_tenant_isolation(client, as_tenant, make_tenant):
    created = await _create_workflow(client)

    tenant_b_id, user_b_id, role_b_id = await make_tenant(
        "tenant-b", "tenant-b-user@example.com"
    )
    as_tenant(tenant_b_id, user_b_id, role_b_id)
    response = await client.get(f"/api/v1/workflows/{created['id']}")
    assert response.status_code == 404

    response = await client.get("/api/v1/workflows")
    assert response.json() == []
