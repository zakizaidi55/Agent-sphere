import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.models.agent import AgentExecution

pytestmark = pytest.mark.asyncio


async def _create_agent(client, name: str = "Support Agent") -> dict:
    payload = {
        "name": name,
        "description": "Handles support triage",
        "version": {
            "role": "assistant",
            "system_prompt": "You are a support agent",
            "model_provider": "openai",
            "model_name": "gpt-4o-mini",
            "temperature": 0.2,
            "max_tokens": 512,
            "timeout": 30,
            "input_schema": {"required": ["question"]},
            "output_schema": {"required": ["response"]},
            "configuration": {"user_prompt": "Answer: {input[question]}"},
            "tools": [],
            "knowledge_bases": [],
        },
    }
    response = await client.post("/api/v1/agents", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_and_list_agents(client):
    created = await _create_agent(client)
    assert created["agent"]["name"] == "Support Agent"
    assert created["draft"]["version_number"] == 1

    listed = await client.get("/api/v1/agents")
    assert listed.status_code == 200
    names = {agent["name"] for agent in listed.json()}
    assert "Support Agent" in names


async def test_update_and_delete_agent(client):
    created = await _create_agent(client)
    agent_id = created["agent"]["id"]

    updated = await client.patch(
        f"/api/v1/agents/{agent_id}",
        json={"name": "Updated Agent", "description": "updated"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Updated Agent"

    deleted = await client.delete(f"/api/v1/agents/{agent_id}")
    assert deleted.status_code == 204

    missing = await client.get(f"/api/v1/agents/{agent_id}")
    assert missing.status_code == 404


async def test_publish_creates_immutable_version_and_new_draft(client):
    created = await _create_agent(client)
    agent_id = created["agent"]["id"]

    publish = await client.post(f"/api/v1/agents/{agent_id}/publish")
    assert publish.status_code == 200
    assert publish.json()["version"]["status"] == "published"

    detail = await client.get(f"/api/v1/agents/{agent_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["agent"]["published_version_number"] == 1
    assert body["draft"]["status"] == "draft"
    assert body["draft"]["version_number"] == 2


async def test_create_version_and_lookup(client):
    created = await _create_agent(client)
    agent_id = created["agent"]["id"]

    create_version_payload = {
        "version": {
            "role": "assistant",
            "system_prompt": "You are v2",
            "model_provider": "openai",
            "model_name": "gpt-4o-mini",
            "temperature": 0.1,
            "max_tokens": 256,
            "timeout": 20,
            "input_schema": {},
            "output_schema": {},
            "configuration": {"user_prompt": "Hi {input[name]}"},
            "tools": [],
            "knowledge_bases": [],
        }
    }

    created_version = await client.post(
        f"/api/v1/agents/{agent_id}/versions", json=create_version_payload
    )
    assert created_version.status_code == 201
    version = created_version.json()
    assert version["version_number"] == 2

    listed_versions = await client.get(f"/api/v1/agents/{agent_id}/versions")
    assert listed_versions.status_code == 200
    assert len(listed_versions.json()) >= 2

    version_lookup = await client.get(
        f"/api/v1/agents/{agent_id}/versions/{version['id']}"
    )
    assert version_lookup.status_code == 200
    assert version_lookup.json()["id"] == version["id"]


async def test_agent_test_execution_with_mocked_provider(client):
    created = await _create_agent(client)
    agent_id = created["agent"]["id"]

    await client.post(f"/api/v1/agents/{agent_id}/publish")

    fake_response = AsyncMock()
    fake_response.output_text = "Hello from provider"
    fake_response.model = "gpt-4o-mini"
    fake_response.provider = "openai"
    fake_response.raw_output = {"content": "Hello from provider"}
    fake_response.token_usage = {"total_tokens": 12}

    with patch("app.services.model_providers.OpenAIProvider.invoke", AsyncMock(return_value=fake_response)):
        test_response = await client.post(
            f"/api/v1/agents/{agent_id}/test",
            json={"input": {"question": "How are you?"}},
        )

    assert test_response.status_code == 200, test_response.text
    execution = test_response.json()["execution"]
    assert execution["status"] == "completed"
    assert execution["output_payload"]["response"] == "Hello from provider"
    assert execution["token_usage"]["total_tokens"] == 12

    history = await client.get(f"/api/v1/agents/{agent_id}/executions")
    assert history.status_code == 200
    assert len(history.json()) >= 1


async def test_agent_input_validation_rejected(client):
    created = await _create_agent(client)
    agent_id = created["agent"]["id"]
    await client.post(f"/api/v1/agents/{agent_id}/publish")

    response = await client.post(
        f"/api/v1/agents/{agent_id}/test",
        json={"input": {"wrong": "shape"}},
    )
    assert response.status_code == 400
    assert "missing required fields" in response.json()["detail"]


async def test_cross_tenant_agent_access_isolation(client, as_tenant, make_tenant):
    created = await _create_agent(client)
    agent_id = created["agent"]["id"]

    tenant_b_id, user_b_id, role_b_id = await make_tenant(
        "agent-tenant-b", "agent-tenant-b-user@example.com"
    )
    as_tenant(tenant_b_id, user_b_id, role_b_id)

    response = await client.get(f"/api/v1/agents/{agent_id}")
    assert response.status_code == 404


async def test_provider_error_is_persisted_and_returned(client):
    created = await _create_agent(client)
    agent_id = created["agent"]["id"]
    await client.post(f"/api/v1/agents/{agent_id}/publish")

    with patch(
        "app.services.model_providers.OpenAIProvider.invoke",
        AsyncMock(side_effect=Exception("provider down")),
    ):
        response = await client.post(
            f"/api/v1/agents/{agent_id}/test",
            json={"input": {"question": "ping"}},
        )

    assert response.status_code == 502

    executions = await client.get(f"/api/v1/agents/{agent_id}/executions")
    assert executions.status_code == 200
    assert executions.json()[0]["status"] == "failed"
