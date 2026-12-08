import pytest
import uuid
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.models.workflow import WorkflowExecution
from app.workers.workflow_jobs import process_workflow_execution_job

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
            "config": {"output_key": "result"},
        },
    ],
    "edges": [{"id": "e1", "source": "trigger_1", "target": "output_1"}],
    "variables": {},
}


async def _create_published_workflow(client) -> dict:
    created = (await client.post("/api/v1/workflows", json={"name": "Tenant A WF"})).json()
    await client.put(
        f"/api/v1/workflows/{created['id']}/definition",
        json={"definition": _LINEAR_DEFINITION},
    )
    await client.post(f"/api/v1/workflows/{created['id']}/publish")
    return created


async def _process_execution(db_session, execution_id: str):
    async with db_session() as session:
        result = await session.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == uuid.UUID(execution_id))
        )
        execution = result.scalar_one()
        tenant_id = str(execution.tenant_id)

    with patch("app.workers.workflow_jobs.AsyncSessionLocal", new=db_session):
        await process_workflow_execution_job(
            {"worker_id": "test-worker"}, execution_id, tenant_id
        )


async def test_tenant_cannot_access_another_tenants_workflow(client, as_tenant, make_tenant):
    workflow = await _create_published_workflow(client)

    tenant_b_id, user_b_id, role_b_id = await make_tenant(
        "tenant-b-wf", "tenant-b-wf@example.com"
    )
    as_tenant(tenant_b_id, user_b_id, role_b_id)

    response = await client.get(f"/api/v1/workflows/{workflow['id']}")
    assert response.status_code == 404

    execute_response = await client.post(
        f"/api/v1/workflows/{workflow['id']}/execute", json={"input_data": {}}
    )
    assert execute_response.status_code == 404


async def test_tenant_cannot_access_another_tenants_execution(client, as_tenant, make_tenant, db_session):
    workflow = await _create_published_workflow(client)
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock()):
        execution = (
            await client.post(
                f"/api/v1/workflows/{workflow['id']}/execute", json={"input_data": {}}
            )
        ).json()
    assert execution["status"] == "queued"
    await _process_execution(db_session, execution["id"])

    tenant_b_id, user_b_id, role_b_id = await make_tenant(
        "tenant-b-exec", "tenant-b-exec@example.com"
    )
    as_tenant(tenant_b_id, user_b_id, role_b_id)

    response = await client.get(f"/api/v1/executions/{execution['id']}")
    assert response.status_code == 404

    nodes_response = await client.get(f"/api/v1/executions/{execution['id']}/nodes")
    assert nodes_response.status_code == 404

    list_response = await client.get("/api/v1/executions")
    assert list_response.json() == []
