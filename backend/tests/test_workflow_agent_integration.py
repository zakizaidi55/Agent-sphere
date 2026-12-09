from unittest.mock import AsyncMock, patch
import uuid

import pytest
from sqlalchemy import select

from app.models.workflow import WorkflowExecution
from app.workers.workflow_jobs import process_workflow_execution_job

pytestmark = pytest.mark.asyncio


def _agent_workflow_definition(agent_id: str) -> dict:
    return {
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
                "id": "agent_1",
                "type": "ai_agent",
                "name": "Agent",
                "position": {"x": 1, "y": 0},
                "config": {
                    "agent_id": agent_id,
                    "agent_version_number": 1,
                },
            },
            {
                "id": "output_1",
                "type": "output",
                "name": "Out",
                "position": {"x": 2, "y": 0},
                "config": {"output_key": "result"},
            },
        ],
        "edges": [
            {"id": "e1", "source": "trigger_1", "target": "agent_1"},
            {"id": "e2", "source": "agent_1", "target": "output_1"},
        ],
        "variables": {},
    }


async def test_workflow_ai_agent_node_executes_managed_agent(client, db_session):
    agent_create = await client.post(
        "/api/v1/agents",
        json={
            "name": "Workflow Agent",
            "description": "for workflow integration",
            "version": {
                "role": "assistant",
                "system_prompt": "You are integrated",
                "model_provider": "openai",
                "model_name": "gpt-4o-mini",
                "temperature": 0.2,
                "max_tokens": 256,
                "timeout": 30,
                "input_schema": {},
                "output_schema": {},
                "configuration": {"user_prompt": "Hello"},
                "tools": [],
                "knowledge_bases": [],
            },
        },
    )
    assert agent_create.status_code == 201
    agent_id = agent_create.json()["agent"]["id"]

    publish_agent = await client.post(f"/api/v1/agents/{agent_id}/publish")
    assert publish_agent.status_code == 200

    workflow_create = await client.post("/api/v1/workflows", json={"name": "Uses Agent"})
    assert workflow_create.status_code == 201
    workflow_id = workflow_create.json()["id"]

    update = await client.put(
        f"/api/v1/workflows/{workflow_id}/definition",
        json={"definition": _agent_workflow_definition(agent_id)},
    )
    assert update.status_code == 200, update.text

    workflow_publish = await client.post(f"/api/v1/workflows/{workflow_id}/publish")
    assert workflow_publish.status_code == 200, workflow_publish.text

    fake_provider_response = AsyncMock()
    fake_provider_response.output_text = "managed agent response"
    fake_provider_response.model = "gpt-4o-mini"
    fake_provider_response.provider = "openai"
    fake_provider_response.raw_output = {"content": "managed agent response"}
    fake_provider_response.token_usage = {"total_tokens": 7}

    with patch(
        "app.services.model_providers.OpenAIProvider.invoke",
        AsyncMock(return_value=fake_provider_response),
    ):
        with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock()):
            execution = await client.post(
                f"/api/v1/workflows/{workflow_id}/execute",
                json={"input_data": {"foo": "bar"}},
            )

        assert execution.status_code == 201, execution.text
        execution_body = execution.json()
        assert execution_body["status"] == "queued"

        await _process_execution(db_session, execution_body["id"])

    detail = await client.get(f"/api/v1/executions/{execution_body['id']}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "completed", detail.json()
    assert detail.json()["outputData"]["result"]["response"] == "managed agent response"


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
