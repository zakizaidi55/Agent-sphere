from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from arq.worker import Retry
from sqlalchemy import select

from app.models.workflow import ExecutionStatus, WorkflowExecution
from app.workers.workflow_jobs import on_worker_startup, process_workflow_execution_job

pytestmark = pytest.mark.asyncio


def _basic_definition() -> dict:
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


def _failing_agent_definition() -> dict:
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
                "config": {"user_prompt": "say hi"},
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


async def _create_and_publish(client, definition: dict, name="Worker WF") -> dict:
    created = (await client.post("/api/v1/workflows", json={"name": name})).json()
    update_response = await client.put(
        f"/api/v1/workflows/{created['id']}/definition", json={"definition": definition}
    )
    assert update_response.status_code == 200
    publish_response = await client.post(f"/api/v1/workflows/{created['id']}/publish")
    assert publish_response.status_code == 200
    return created


async def _queue_execution(client, workflow_id: str, payload: dict | None = None):
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock()) as enqueue:
        response = await client.post(
            f"/api/v1/workflows/{workflow_id}/execute",
            json={"input_data": payload or {}},
        )
    assert response.status_code == 201, response.text
    queued = response.json()
    return queued, enqueue


async def _process(db_session, execution_id: str):
    async with db_session() as session:
        result = await session.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == execution_id)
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


async def test_execute_enqueues_and_returns_execution_id(client):
    created = await _create_and_publish(client, _basic_definition(), name="Queue WF")

    queued, enqueue = await _queue_execution(client, created["id"], {"name": "x"})

    assert queued["status"] == "queued"
    assert queued["id"]
    assert queued["queueJobId"]
    enqueue.assert_awaited_once()


async def test_worker_processes_execution_successfully(client, db_session):
    created = await _create_and_publish(client, _basic_definition(), name="Success WF")
    queued, _ = await _queue_execution(client, created["id"], {"n": 1})

    await _process(db_session, queued["id"])

    detail = (await client.get(f"/api/v1/executions/{queued['id']}")) .json()
    assert detail["status"] == "completed"
    assert detail["outputData"] == {"result": "ok"}


async def test_cancel_queued_execution(client):
    created = await _create_and_publish(client, _basic_definition(), name="Cancel WF")
    queued, _ = await _queue_execution(client, created["id"])

    cancelled = (
        await client.post(f"/api/v1/executions/{queued['id']}/cancel")
    ).json()
    assert cancelled["status"] == "cancelled"


async def test_retry_failed_execution_creates_new_execution(client, db_session, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    created = await _create_and_publish(client, _failing_agent_definition(), name="Retry WF")
    queued, _ = await _queue_execution(client, created["id"])
    await _set_max_retries(db_session, queued["id"], 0)

    await _process(db_session, queued["id"])

    with patch("app.api.v1.executions.enqueue_workflow_execution_job", new=AsyncMock()):
        retried = (
            await client.post(f"/api/v1/executions/{queued['id']}/retry")
        ).json()
    assert retried["id"] != queued["id"]
    assert retried["status"] == "queued"


async def test_worker_applies_retry_backoff_and_dead_letters(client, db_session, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    created = await _create_and_publish(client, _failing_agent_definition(), name="Backoff WF")
    queued, _ = await _queue_execution(client, created["id"])
    await _set_max_retries(db_session, queued["id"], 1)

    with pytest.raises(Retry):
        await _process(db_session, queued["id"])

    # Second attempt exceeds max_retries and is dead-lettered.
    await _process(db_session, queued["id"])

    detail = (await client.get(f"/api/v1/executions/{queued['id']}")) .json()
    assert detail["status"] == "failed"
    assert detail["retryCount"] == 1
    assert detail["deadLetteredAt"] is not None


async def test_idempotency_key_prevents_duplicate_execution_records(client):
    created = await _create_and_publish(client, _basic_definition(), name="Idempotent WF")

    with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock()):
        first = await client.post(
            f"/api/v1/workflows/{created['id']}/execute",
            json={"input_data": {"x": 1}, "idempotency_key": "same-key"},
        )
        second = await client.post(
            f"/api/v1/workflows/{created['id']}/execute",
            json={"input_data": {"x": 1}, "idempotency_key": "same-key"},
        )

    first_json = first.json()
    second_json = second.json()
    assert first_json["id"] == second_json["id"]


async def test_worker_recovery_requeues_stale_running_execution(client, db_session):
    created = await _create_and_publish(client, _basic_definition(), name="Recovery WF")
    queued, _ = await _queue_execution(client, created["id"])

    async with db_session() as session:
        result = await session.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == queued["id"])
        )
        execution = result.scalar_one()
        execution.status = ExecutionStatus.running
        execution.last_heartbeat_at = datetime.now(UTC) - timedelta(hours=1)
        await session.commit()

    class FakeRedis:
        def __init__(self) -> None:
            self.enqueued: list[tuple[str, str, str, str]] = []

        async def enqueue_job(
            self,
            func_name,
            execution_id,
            tenant_id,
            _job_id=None,
            _queue_name=None,
        ):
            self.enqueued.append((func_name, execution_id, tenant_id, _job_id))

    fake_redis = FakeRedis()
    with patch("app.workers.workflow_jobs.AdminSessionLocal", new=db_session):
        await on_worker_startup({"redis": fake_redis})

    assert fake_redis.enqueued


async def test_cross_tenant_cannot_cancel_other_execution(client, make_tenant, as_tenant):
    created = await _create_and_publish(client, _basic_definition(), name="Isolation WF")
    queued, _ = await _queue_execution(client, created["id"])

    tenant_b_id, user_b_id, role_b_id = await make_tenant(
        "tenant-b", "tenant-b-user@example.com", role_name="owner"
    )
    as_tenant(tenant_b_id, user_b_id, role_b_id)

    response = await client.post(f"/api/v1/executions/{queued['id']}/cancel")
    assert response.status_code == 404


async def test_cancel_requires_execute_permission(client, make_tenant, as_tenant):
    tenant_id, user_id, role_id = await make_tenant(
        "tenant-viewer", "tenant-viewer@example.com", role_name="viewer"
    )
    as_tenant(tenant_id, user_id, role_id)

    response = await client.post("/api/v1/executions/11111111-1111-1111-1111-111111111111/cancel")
    assert response.status_code == 403


async def test_execution_timeout_is_persisted(client, db_session):
    created = await _create_and_publish(client, _basic_definition(), name="Timeout WF")

    with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock()):
        queued = (
            await client.post(
                f"/api/v1/workflows/{created['id']}/execute",
                json={"input_data": {}, "timeout_seconds": 1},
            )
        ).json()

    await _set_max_retries(db_session, queued["id"], 0)

    class SlowCompiled:
        async def ainvoke(self, _state):
            await asyncio.sleep(2)
            return {"final_output": {"result": "never"}}

    with patch("app.engine.executor.compile_workflow", return_value=SlowCompiled()):
        await _process(db_session, queued["id"])

    detail = (await client.get(f"/api/v1/executions/{queued['id']}")) .json()
    assert detail["status"] == "failed"
    assert "timed out" in (detail["errorMessage"] or "")
