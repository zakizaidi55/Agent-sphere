"""Event registry + dispatch: matching, filters, idempotency, loops, tenants."""

import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.trigger import TriggerRun
from app.models.workflow import WorkflowExecution
from app.services.event_dispatch import dispatch_event
from app.services.event_registry import (
    EventDefinition,
    EventPayload,
    EventValidationError,
    get_event_definition,
    register_event,
    validate_event_payload,
)

from .trigger_helpers import BASE, basic_definition, create_trigger, create_workflow, patch_enqueue


async def _tenant_id(db_session):
    from app.models.trigger import WorkflowTrigger

    async with db_session() as s:
        return (await s.execute(select(WorkflowTrigger.tenant_id))).scalars().first()


async def _executions(db_session):
    async with db_session() as s:
        return (await s.execute(select(WorkflowExecution).order_by(WorkflowExecution.created_at))).scalars().all()


def _wf_payload(execution_id, workflow_id, status="completed"):
    return {"execution_id": str(execution_id), "workflow_id": str(workflow_id), "status": status}


async def test_registry_validation_and_extension():
    assert get_event_definition("workflow.execution.completed") is not None
    with pytest.raises(EventValidationError):
        validate_event_payload("workflow.execution.completed", {"status": "x"})
    with pytest.raises(EventValidationError):
        validate_event_payload("no.such.event", {})
    assert validate_event_payload("approval.completed", {"approval_id": "a", "decision": "approved"})["decision"] == "approved"

    class Custom(EventPayload):
        thing: str

    register_event(EventDefinition("integration.test.thing", "x", Custom, frozenset({"thing"}), source="integration"))
    assert validate_event_payload("integration.test.thing", {"thing": "t"}) == {"thing": "t"}
    with pytest.raises(ValueError):
        register_event(EventDefinition("integration.test.thing", "dup", Custom))


async def test_event_triggers_matching_and_filters(client, db_session):
    source_wf = await create_workflow(client, basic_definition(), name="Source")
    target = await create_workflow(client, basic_definition(), name="Reactor")
    other = await create_workflow(client, basic_definition(), name="Other")
    cfg = lambda f=None: {"eventType": "workflow.execution.completed", "filters": f or {}}
    t_all = await create_trigger(client, target["id"], "event", "any", cfg())
    t_filtered = await create_trigger(client, target["id"], "event", "src only", cfg({"workflow_id": source_wf["id"]}))
    t_nomatch = await create_trigger(client, other["id"], "event", "other only", cfg({"workflow_id": str(uuid.uuid4())}))
    t_wrong_type = await create_trigger(client, other["id"], "event", "failed only", {"eventType": "workflow.execution.failed"})
    t_paused = await create_trigger(client, other["id"], "event", "paused", cfg())
    await client.post(f"{BASE}/triggers/{t_paused['id']}/pause")

    tenant = await _tenant_id(db_session)
    eid = uuid.uuid4()
    with patch_enqueue() as enqueue:
        results = await dispatch_event(
            tenant_id=tenant,
            event_type="workflow.execution.completed",
            event_id="evt-1",
            payload=_wf_payload(eid, source_wf["id"]),
        )
    fired = {str(r.run.trigger_id) for r in results if r.execution}
    assert fired == {t_all["id"], t_filtered["id"]}
    assert enqueue.await_count == 2
    execs = await _executions(db_session)
    assert {str(e.workflow_id) for e in execs} == {target["id"]}
    ev = execs[0].input_data["event"]
    assert ev["type"] == "workflow.execution.completed" and ev["payload"]["execution_id"] == str(eid)
    assert execs[0].metadata_json["trigger"]["type"] == "event"


async def test_event_idempotency(client, db_session):
    wf = await create_workflow(client, basic_definition())
    target = await create_workflow(client, basic_definition(), name="T")
    await create_trigger(client, target["id"], "event", "t", {"eventType": "workflow.execution.completed"})
    tenant = await _tenant_id(db_session)
    kwargs = dict(
        tenant_id=tenant,
        event_type="workflow.execution.completed",
        event_id="dup-1",
        payload=_wf_payload(uuid.uuid4(), wf["id"]),
    )
    with patch_enqueue() as enqueue:
        first = await dispatch_event(**kwargs)
        second = await dispatch_event(**kwargs)
        third = await dispatch_event(**{**kwargs, "event_id": "dup-2"})
    assert [bool(r.execution) for r in first] == [True]
    assert [(r.created, r.execution) for r in second] == [(False, None)]
    assert len(third) == 1 and third[0].execution is not None
    assert len(await _executions(db_session)) == 2
    assert enqueue.await_count == 2


async def test_invalid_payload_rejected_and_never_fires(client, db_session):
    target = await create_workflow(client, basic_definition())
    await create_trigger(client, target["id"], "event", "t", {"eventType": "workflow.execution.completed"})
    tenant = await _tenant_id(db_session)
    with patch_enqueue() as enqueue, pytest.raises(EventValidationError):
        await dispatch_event(tenant_id=tenant, event_type="workflow.execution.completed", event_id="bad", payload={"nope": 1})
    enqueue.assert_not_awaited()


async def test_event_tenant_isolation(client, db_session, make_tenant, as_tenant):
    wf_a = await create_workflow(client, basic_definition(), name="A")
    await create_trigger(client, wf_a["id"], "event", "A listens", {"eventType": "workflow.execution.completed"})
    tenant_a = await _tenant_id(db_session)

    tenant_b, user_b, role_b = await make_tenant("tenant-b", "b@example.com")
    as_tenant(tenant_b, user_b, role_b)
    wf_b = await create_workflow(client, basic_definition(), name="B")
    await create_trigger(client, wf_b["id"], "event", "B listens", {"eventType": "workflow.execution.completed"})

    with patch_enqueue():
        results = await dispatch_event(
            tenant_id=tenant_b, event_type="workflow.execution.completed", event_id="b-1",
            payload=_wf_payload(uuid.uuid4(), wf_b["id"]),
        )
    assert len(results) == 1
    execs = await _executions(db_session)
    assert len(execs) == 1 and execs[0].tenant_id == tenant_b and str(execs[0].workflow_id) == wf_b["id"]
    assert tenant_a != tenant_b


async def test_self_trigger_loop_prevented(client, db_session):
    """A workflow listening for its own completion must not re-trigger itself."""
    from app.workers.workflow_jobs import process_workflow_execution_job

    wf = await create_workflow(client, basic_definition(), name="Loopy")
    trig = await create_trigger(client, wf["id"], "event", "self", {"eventType": "workflow.execution.completed"})
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job"):
        ex = (await client.post(f"{BASE}/workflows/{wf['id']}/execute", json={"input_data": {}})).json()
    tenant = str(await _tenant_id(db_session))
    with patch_enqueue() as enqueue, patch("app.workers.workflow_jobs.AsyncSessionLocal", new=db_session):
        await process_workflow_execution_job({"worker_id": "t"}, ex["id"], tenant)
    enqueue.assert_not_awaited()
    assert len(await _executions(db_session)) == 1
    async with db_session() as s:
        runs = (await s.execute(select(TriggerRun).where(TriggerRun.trigger_id == uuid.UUID(trig["id"])))).scalars().all()
    assert [r.status for r in runs] == ["skipped_loop"]


async def test_chain_a_to_b_runs_but_b_back_to_a_is_blocked(client, db_session):
    from app.workers.workflow_jobs import process_workflow_execution_job

    wf_a = await create_workflow(client, basic_definition(), name="A")
    wf_b = await create_workflow(client, basic_definition(), name="B")
    ab = await create_trigger(client, wf_b["id"], "event", "B after A", {"eventType": "workflow.execution.completed", "filters": {"workflow_id": wf_a["id"]}})
    ba = await create_trigger(client, wf_a["id"], "event", "A after B", {"eventType": "workflow.execution.completed", "filters": {"workflow_id": wf_b["id"]}})
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job"):
        ex = (await client.post(f"{BASE}/workflows/{wf_a['id']}/execute", json={"input_data": {}})).json()
    tenant = str(await _tenant_id(db_session))

    async def run(execution_id):
        with patch("app.workers.workflow_jobs.AsyncSessionLocal", new=db_session):
            await process_workflow_execution_job({"worker_id": "t"}, execution_id, tenant)

    with patch_enqueue() as enqueue:
        await run(ex["id"])  # A completes -> B queued
        assert enqueue.await_count == 1
        b_exec = [e for e in await _executions(db_session) if str(e.workflow_id) == wf_b["id"]]
        assert len(b_exec) == 1 and b_exec[0].metadata_json["trigger"]["chain"] == [wf_a["id"]]
        await run(str(b_exec[0].id))  # B completes -> A is already in the chain
        assert enqueue.await_count == 1
    async with db_session() as s:
        runs = {
            str(r.trigger_id): r.status
            for r in (await s.execute(select(TriggerRun))).scalars().all()
        }
    assert runs[ab["id"]] == "enqueued" and runs[ba["id"]] == "skipped_loop"
    assert len(await _executions(db_session)) == 2


async def test_depth_limit(client, db_session, monkeypatch):
    monkeypatch.setenv("EVENT_TRIGGER_MAX_DEPTH", "0")
    from app.core.config import get_settings

    get_settings.cache_clear()
    src = await create_workflow(client, basic_definition(), name="S")
    tgt = await create_workflow(client, basic_definition(), name="T")
    await create_trigger(client, tgt["id"], "event", "t", {"eventType": "workflow.execution.completed"})
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job"):
        ex = (await client.post(f"{BASE}/workflows/{src['id']}/execute", json={"input_data": {}})).json()
    tenant = await _tenant_id(db_session)
    with patch_enqueue() as enqueue:
        results = await dispatch_event(
            tenant_id=tenant, event_type="workflow.execution.completed", event_id="d",
            payload=_wf_payload(ex["id"], src["id"]), source_execution_id=uuid.UUID(ex["id"]),
        )
    assert [r.status for r in results] == ["skipped_loop"]
    enqueue.assert_not_awaited()


async def test_failed_workflow_event_emitted_when_retries_exhausted(client, db_session, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from app.core.config import get_settings
    from app.workers.workflow_jobs import process_workflow_execution_job
    from arq.worker import Retry

    get_settings.cache_clear()
    failing = basic_definition()
    failing["nodes"].insert(
        1,
        {"id": "agent_1", "type": "ai_agent", "name": "A", "position": {"x": 0, "y": 0}, "config": {"user_prompt": "hi"}},
    )
    failing["edges"] = [
        {"id": "e1", "source": "trigger_1", "target": "agent_1"},
        {"id": "e2", "source": "agent_1", "target": "output_1"},
    ]
    src = await create_workflow(client, failing, name="Fails")
    watcher = await create_workflow(client, basic_definition(), name="Watcher")
    await create_trigger(client, watcher["id"], "event", "on fail", {"eventType": "workflow.execution.failed", "filters": {"workflow_id": src["id"]}})
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job"):
        ex = (await client.post(f"{BASE}/workflows/{src['id']}/execute", json={"input_data": {}})).json()
    tenant = str(await _tenant_id(db_session))
    async with db_session() as s:
        row = (await s.execute(select(WorkflowExecution).where(WorkflowExecution.id == uuid.UUID(ex["id"])))).scalar_one()
        row.max_retries = 0
        await s.commit()
    with patch_enqueue() as enqueue, patch("app.workers.workflow_jobs.AsyncSessionLocal", new=db_session):
        await process_workflow_execution_job({"worker_id": "t"}, ex["id"], tenant)
    assert enqueue.await_count == 1
    watcher_execs = [e for e in await _executions(db_session) if str(e.workflow_id) == watcher["id"]]
    assert len(watcher_execs) == 1
    assert watcher_execs[0].input_data["event"]["type"] == "workflow.execution.failed"
