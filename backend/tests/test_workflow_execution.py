from unittest.mock import AsyncMock, patch
import uuid

import pytest
from arq.worker import Retry
from sqlalchemy import select

from app.core.config import get_settings
from app.models.workflow import WorkflowExecution
from app.workers.workflow_jobs import process_workflow_execution_job

pytestmark = pytest.mark.asyncio


def _linear_definition(agent_config: dict | None = None) -> dict:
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
                "config": agent_config or {"user_prompt": "Say hi to {{input.name}}"},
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


def _condition_definition() -> dict:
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
                "id": "condition_1",
                "type": "condition",
                "name": "Check",
                "position": {"x": 1, "y": 0},
                "config": {"field": "input.score", "operator": "greater_than", "value": 5},
            },
            {
                "id": "output_high",
                "type": "output",
                "name": "High",
                "position": {"x": 2, "y": 0},
                "config": {"output_key": "result", "source_node_id": "condition_1"},
            },
            {
                "id": "output_low",
                "type": "output",
                "name": "Low",
                "position": {"x": 2, "y": 1},
                "config": {"output_key": "result", "source_node_id": "condition_1"},
            },
        ],
        "edges": [
            {"id": "e1", "source": "trigger_1", "target": "condition_1"},
            {
                "id": "e2",
                "source": "condition_1",
                "sourceHandle": "true",
                "target": "output_high",
            },
            {
                "id": "e3",
                "source": "condition_1",
                "sourceHandle": "false",
                "target": "output_low",
            },
        ],
        "variables": {},
    }


def _age_checker_definition() -> dict:
    """condition node whose two output branches each return a static
    literal value (`output.config.value`) instead of extracting an
    upstream node's output."""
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
                "id": "condition_1",
                "type": "condition",
                "name": "Age Check",
                "position": {"x": 1, "y": 0},
                "config": {"field": "input.age", "operator": "greater_than", "value": 20},
            },
            {
                "id": "output_good",
                "type": "output",
                "name": "Good",
                "position": {"x": 2, "y": 0},
                "config": {"output_key": "verdict", "value": "good boy"},
            },
            {
                "id": "output_bad",
                "type": "output",
                "name": "Bad",
                "position": {"x": 2, "y": 1},
                "config": {"output_key": "verdict", "value": "bad boy"},
            },
        ],
        "edges": [
            {"id": "e1", "source": "trigger_1", "target": "condition_1"},
            {
                "id": "e2",
                "source": "condition_1",
                "sourceHandle": "true",
                "target": "output_good",
            },
            {
                "id": "e3",
                "source": "condition_1",
                "sourceHandle": "false",
                "target": "output_bad",
            },
        ],
        "variables": {},
    }


async def _create_and_publish(client, definition: dict, name="Test Workflow") -> dict:
    created = (await client.post("/api/v1/workflows", json={"name": name})).json()
    update_response = await client.put(
        f"/api/v1/workflows/{created['id']}/definition", json={"definition": definition}
    )
    assert update_response.status_code == 200
    publish_response = await client.post(f"/api/v1/workflows/{created['id']}/publish")
    assert publish_response.status_code == 200, publish_response.text
    return created


async def _queue_execution(client, workflow_id: str, payload: dict | None = None):
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock()):
        response = await client.post(
            f"/api/v1/workflows/{workflow_id}/execute",
            json={"input_data": payload or {}},
        )
    assert response.status_code == 201, response.text
    queued = response.json()
    assert queued["status"] == "queued"
    return queued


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


async def _set_max_retries(db_session, execution_id: str, max_retries: int):
    async with db_session() as session:
        result = await session.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == uuid.UUID(execution_id))
        )
        execution = result.scalar_one()
        execution.max_retries = max_retries
        await session.commit()


async def test_create_workflow(client):
    response = await client.post("/api/v1/workflows", json={"name": "New Workflow"})
    assert response.status_code == 201
    assert response.json()["name"] == "New Workflow"
    assert response.json()["status"] == "draft"


async def test_validate_endpoint(client):
    created = (await client.post("/api/v1/workflows", json={"name": "Validate Me"})).json()
    await client.put(
        f"/api/v1/workflows/{created['id']}/definition",
        json={"definition": _linear_definition()},
    )
    response = await client.post(f"/api/v1/workflows/{created['id']}/validate")
    assert response.status_code == 200
    assert response.json() == {"valid": True, "errors": []}


async def test_validate_endpoint_reports_errors(client):
    created = (await client.post("/api/v1/workflows", json={"name": "Invalid"})).json()
    bad_definition = {
        "schemaVersion": 1,
        "nodes": [
            {
                "id": "agent_1",
                "type": "ai_agent",
                "name": "Agent",
                "position": {"x": 0, "y": 0},
                "config": {},
            }
        ],
        "edges": [],
        "variables": {},
    }
    await client.put(
        f"/api/v1/workflows/{created['id']}/definition", json={"definition": bad_definition}
    )
    response = await client.post(f"/api/v1/workflows/{created['id']}/validate")
    body = response.json()
    assert body["valid"] is False
    codes = {e["code"] for e in body["errors"]}
    assert "missing_trigger" in codes
    assert "missing_output" in codes
    assert "missing_config" in codes


async def test_publish_rejects_invalid_definition(client):
    created = (await client.post("/api/v1/workflows", json={"name": "Bad Publish"})).json()
    response = await client.post(f"/api/v1/workflows/{created['id']}/publish")
    assert response.status_code == 422


async def test_publish_creates_new_draft_and_versions_list(client):
    created = await _create_and_publish(client, _linear_definition())

    versions_response = await client.get(f"/api/v1/workflows/{created['id']}/versions")
    versions = versions_response.json()
    assert len(versions) == 2
    statuses = {v["status"] for v in versions}
    assert statuses == {"published", "draft"}

    workflow_response = (await client.get(f"/api/v1/workflows/{created['id']}")).json()
    assert workflow_response["status"] == "published"
    assert workflow_response["latestVersion"] == 2
    assert workflow_response["publishedVersion"] == 1


async def test_restore_copies_previous_version_into_current_draft(client):
    created = await _create_and_publish(client, _linear_definition())

    draft_override = {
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
                "config": {"output_key": "changed"},
            },
        ],
        "edges": [{"id": "e1", "source": "trigger_1", "target": "output_1"}],
        "variables": {},
    }
    update_response = await client.put(
        f"/api/v1/workflows/{created['id']}/definition",
        json={"definition": draft_override},
    )
    assert update_response.status_code == 200

    restore_response = await client.post(
        f"/api/v1/workflows/{created['id']}/versions/1/restore"
    )
    assert restore_response.status_code == 200
    restored = restore_response.json()

    assert restored["draft"]["version"] == 2
    restored_nodes = restored["draft"]["definition"]["nodes"]
    agent_node = next(node for node in restored_nodes if node["id"] == "agent_1")
    assert agent_node["config"]["user_prompt"] == "Say hi to {{input.name}}"

    versions_response = await client.get(f"/api/v1/workflows/{created['id']}/versions")
    versions = versions_response.json()
    assert len(versions) == 2


async def test_restore_unknown_version_returns_404(client):
    created = await _create_and_publish(client, _linear_definition())
    response = await client.post(f"/api/v1/workflows/{created['id']}/versions/99/restore")
    assert response.status_code == 404


async def test_execute_before_publish_rejected(client):
    created = (await client.post("/api/v1/workflows", json={"name": "Not Published"})).json()
    await client.put(
        f"/api/v1/workflows/{created['id']}/definition",
        json={"definition": _linear_definition()},
    )
    response = await client.post(
        f"/api/v1/workflows/{created['id']}/execute", json={"input_data": {}}
    )
    assert response.status_code == 400


async def test_ai_agent_fails_clearly_without_api_key(client, monkeypatch, db_session):
    # Force the openai provider with no key configured, regardless of the
    # developer's local .env (e.g. LLM_PROVIDER=ollama for local dev).
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    get_settings.cache_clear()
    created = await _create_and_publish(client, _linear_definition())

    execution = await _queue_execution(client, created["id"], {"name": "World"})
    with pytest.raises(Retry):
        await _process_execution(db_session, execution["id"])

    detail = (await client.get(f"/api/v1/executions/{execution['id']}")).json()
    assert detail["status"] in {"retrying", "failed"}
    if detail["status"] == "failed":
        assert "OPENAI_API_KEY" in (detail["errorMessage"] or "")
    agent_node = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "agent_1")
    assert agent_node["status"] == "failed"
    output_node = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "output_1")
    assert output_node["status"] == "skipped"
    get_settings.cache_clear()


async def test_ai_agent_execution_with_mocked_provider(client, monkeypatch, db_session):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    get_settings.cache_clear()

    fake_response = AsyncMock()
    fake_message = type("FakeMessage", (), {"content": "Hello, World!"})()

    with patch("app.engine.node_executors.ai_agent.ChatOpenAI") as mock_chat_cls:
        mock_llm = mock_chat_cls.return_value
        mock_llm.ainvoke = AsyncMock(return_value=fake_message)

        created = await _create_and_publish(client, _linear_definition())
        execution = await _queue_execution(client, created["id"], {"name": "World"})
        await _process_execution(db_session, execution["id"])

    detail = (await client.get(f"/api/v1/executions/{execution['id']}")).json()
    assert detail["status"] == "completed"
    assert detail["outputData"]["result"]["response"] == "Hello, World!"

    get_settings.cache_clear()


async def test_condition_routes_true_branch(client, db_session):
    created = await _create_and_publish(client, _condition_definition(), name="Condition WF")
    execution = await _queue_execution(client, created["id"], {"score": 10})
    await _process_execution(db_session, execution["id"])
    detail = (await client.get(f"/api/v1/executions/{execution['id']}")).json()
    assert detail["status"] == "completed"
    high_node = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "output_high")
    low_node = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "output_low")
    assert high_node["status"] == "completed"
    assert low_node["status"] == "skipped"


async def test_condition_routes_false_branch(client, db_session):
    created = await _create_and_publish(client, _condition_definition(), name="Condition WF 2")
    execution = await _queue_execution(client, created["id"], {"score": 1})
    await _process_execution(db_session, execution["id"])
    detail = (await client.get(f"/api/v1/executions/{execution['id']}")).json()
    assert detail["status"] == "completed"
    high_node = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "output_high")
    low_node = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "output_low")
    assert high_node["status"] == "skipped"
    assert low_node["status"] == "completed"


async def test_output_literal_value_routes_both_branches(client, db_session):
    created = await _create_and_publish(client, _age_checker_definition(), name="Age Checker")

    good = await _queue_execution(client, created["id"], {"age": 25})
    await _process_execution(db_session, good["id"])
    good_detail = (await client.get(f"/api/v1/executions/{good['id']}")).json()
    assert good_detail["outputData"] == {"verdict": "good boy"}

    bad = await _queue_execution(client, created["id"], {"age": 15})
    await _process_execution(db_session, bad["id"])
    bad_detail = (await client.get(f"/api/v1/executions/{bad['id']}")).json()
    assert bad_detail["outputData"] == {"verdict": "bad boy"}


async def test_execution_history_and_node_persistence(client, db_session):
    created = await _create_and_publish(client, _condition_definition(), name="History WF")
    first = await _queue_execution(client, created["id"], {"score": 10})
    await _process_execution(db_session, first["id"])
    second = await _queue_execution(client, created["id"], {"score": 1})
    await _process_execution(db_session, second["id"])

    history = (await client.get("/api/v1/executions")).json()
    assert len(history) == 2
    assert all(e["workflowId"] == created["id"] for e in history)

    nodes_response = await client.get(f"/api/v1/executions/{history[0]['id']}/nodes")
    assert nodes_response.status_code == 200
    assert len(nodes_response.json()) == 4  # trigger + condition + 2 outputs


async def test_execution_monitoring_overview_history_and_events(client, db_session):
    created = await _create_and_publish(client, _condition_definition(), name="Monitoring WF")
    queued = await _queue_execution(client, created["id"], {"score": 7})
    await _process_execution(db_session, queued["id"])

    detail = (await client.get(f"/api/v1/executions/{queued['id']}"))
    assert detail.status_code == 200
    detail_body = detail.json()
    assert "workflowName" in detail_body
    assert isinstance(detail_body["workflowVersionNumber"], int)
    assert "currentNodeId" in detail_body
    assert "estimatedCostUsd" in detail_body

    overview = await client.get("/api/v1/executions/overview")
    assert overview.status_code == 200
    overview_body = overview.json()
    assert overview_body["total"] >= 1
    assert overview_body["completed"] >= 1
    assert isinstance(overview_body["recent"], list)

    history = await client.get(
        "/api/v1/executions/history",
        params={"page": 1, "page_size": 20, "status": "completed"},
    )
    assert history.status_code == 200
    history_body = history.json()
    assert history_body["total"] >= 1
    assert any(item["id"] == queued["id"] for item in history_body["items"])

    events = await client.get(f"/api/v1/executions/{queued['id']}/events")
    assert events.status_code == 200
    event_rows = events.json()
    assert len(event_rows) > 0
    event_types = {row["eventType"] for row in event_rows}
    assert "execution_queued" in event_types
    assert "execution_started" in event_types
    assert "execution_completed" in event_types
    assert any(row["eventType"] == "node_started" for row in event_rows)

    nodes_response = await client.get(f"/api/v1/executions/{queued['id']}/nodes")
    assert nodes_response.status_code == 200
    nodes = nodes_response.json()
    completed_nodes = [n for n in nodes if n["status"] == "completed"]
    assert completed_nodes
    assert all("durationMs" in node for node in nodes)


def _api_transform_delay_definition() -> dict:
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
                "id": "transform_1",
                "type": "transform_data",
                "name": "Transform",
                "position": {"x": 1, "y": 0},
                "config": {
                    "mode": "template",
                    "expression": '{"ticket":"{{ input.ticketId }}","team":"{{ input.team }}"}',
                },
            },
            {
                "id": "api_1",
                "type": "api_request",
                "name": "API",
                "position": {"x": 2, "y": 0},
                "config": {
                    "method": "POST",
                    "url": "https://example.com/v1/process",
                    "headers": {"x-workflow": "demo"},
                    "body": '{"payload": {{ node_outputs.transform_1.result }}}',
                    "timeoutMs": 5000,
                },
            },
            {
                "id": "delay_1",
                "type": "delay",
                "name": "Delay",
                "position": {"x": 3, "y": 0},
                "config": {"durationSeconds": 0},
            },
            {
                "id": "output_1",
                "type": "output",
                "name": "Output",
                "position": {"x": 4, "y": 0},
                "config": {"output_key": "result", "source_node_id": "api_1"},
            },
        ],
        "edges": [
            {"id": "e1", "source": "trigger_1", "target": "transform_1"},
            {"id": "e2", "source": "transform_1", "target": "api_1"},
            {"id": "e3", "source": "api_1", "target": "delay_1"},
            {"id": "e4", "source": "delay_1", "target": "output_1"},
        ],
        "variables": {},
    }


async def test_api_transform_delay_execution(client, db_session):
    class _Resp:
        status = 200
        content_type = "application/json"

        def json(self):
            return {"ok": True, "id": "abc123"}

        def text(self):
            return '{"ok":true}'

    with patch(
        "app.engine.node_executors.api_request.SafeHttpClient.request",
        new=AsyncMock(return_value=_Resp()),
    ):
        created = await _create_and_publish(
            client,
            _api_transform_delay_definition(),
            name="API Transform Delay WF",
        )
        execution = await _queue_execution(
            client,
            created["id"],
            {"ticketId": "T-100", "team": "support"},
        )
        await _process_execution(db_session, execution["id"])

    detail = (await client.get(f"/api/v1/executions/{execution['id']}")).json()
    assert detail["status"] == "completed"
    assert detail["outputData"]["result"]["status"] == 200
    assert detail["outputData"]["result"]["body"]["ok"] is True


async def test_api_request_failure_path_marks_node_failed(client, db_session):
    class _FailResp:
        status = 503
        content_type = "application/json"

        def json(self):
            return {"error": "upstream unavailable"}

        def text(self):
            return '{"error":"upstream unavailable"}'

    with patch(
        "app.engine.node_executors.api_request.SafeHttpClient.request",
        new=AsyncMock(return_value=_FailResp()),
    ):
        created = await _create_and_publish(
            client,
            _api_transform_delay_definition(),
            name="API Failure WF",
        )
        execution = await _queue_execution(
            client,
            created["id"],
            {"ticketId": "T-ERR", "team": "ops"},
        )
        await _set_max_retries(db_session, execution["id"], 0)
        await _process_execution(db_session, execution["id"])

    detail = (await client.get(f"/api/v1/executions/{execution['id']}")).json()
    assert detail["status"] == "failed"
    api_node = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "api_1")
    assert api_node["status"] == "failed"
