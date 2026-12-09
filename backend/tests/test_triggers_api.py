"""Management API: CRUD, RBAC, tenant isolation, audit, publish sync."""

from sqlalchemy import select

from app.models.identity import AuditLog
from app.models.trigger import WorkflowTrigger

from .trigger_helpers import (
    BASE,
    basic_definition,
    create_trigger,
    create_workflow,
    future_iso,
    schedule_node,
    webhook_node,
)

CRON = {"scheduleType": "cron", "cronExpression": "0 9 * * *", "timezone": "America/New_York"}


async def test_crud_roundtrip_and_audit(client, db_session):
    wf = await create_workflow(client, basic_definition())
    trig = await create_trigger(client, wf["id"], "schedule", "Morning", CRON)
    assert trig["source"] == "api" and trig["state"] == "active" and trig["nextRunAt"]
    assert trig["lastRunAt"] is None and trig["workflowName"] == "Trig WF"

    listed = (await client.get(f"{BASE}/triggers", params={"workflow_id": wf["id"], "type": "schedule"})).json()
    assert [t["id"] for t in listed] == [trig["id"]]

    patched = (
        await client.patch(
            f"{BASE}/triggers/{trig['id']}",
            json={"name": "Renamed", "config": {**CRON, "cronExpression": "30 10 * * *"}},
        )
    ).json()
    assert patched["name"] == "Renamed" and patched["config"]["cronExpression"] == "30 10 * * *"
    assert patched["nextRunAt"] != trig["nextRunAt"]

    bad = await client.patch(f"{BASE}/triggers/{trig['id']}", json={"config": {**CRON, "cronExpression": "bad"}})
    assert bad.status_code == 422

    assert (await client.delete(f"{BASE}/triggers/{trig['id']}")).status_code == 204
    assert (await client.get(f"{BASE}/triggers/{trig['id']}")).status_code == 404

    async with db_session() as s:
        actions = [l.action for l in (await s.execute(select(AuditLog).order_by(AuditLog.created_at))).scalars()]
    assert [a for a in actions if a.startswith("trigger.")] == ["trigger.created", "trigger.updated", "trigger.deleted"]


async def test_create_validation_errors(client):
    wf = await create_workflow(client, basic_definition())
    await create_trigger(client, wf["id"], "schedule", "x", {"scheduleType": "once", "runAt": "2001-01-01T00:00:00", "timezone": "UTC"}, expect=422)
    await create_trigger(client, wf["id"], "schedule", "x", {"scheduleType": "interval", "intervalSeconds": 1}, expect=422)
    await create_trigger(client, wf["id"], "webhook", "x", {"allowedMethods": ["TRACE"]}, expect=422)
    await create_trigger(client, wf["id"], "event", "x", {"eventType": "nope.nothing"}, expect=422)
    await create_trigger(
        client, wf["id"], "event", "x",
        {"eventType": "workflow.execution.completed", "filters": {"bogus": 1}}, expect=422,
    )
    r = await client.post(
        f"{BASE}/triggers",
        json={"workflowId": "00000000-0000-0000-0000-000000000000", "type": "webhook", "name": "x", "config": {}},
    )
    assert r.status_code == 404


async def test_schedule_preview_and_event_registry(client):
    r = await client.post(
        f"{BASE}/triggers/schedule-preview", json={"config": CRON, "count": 3}
    )
    assert r.status_code == 200
    runs = r.json()["runs"]
    assert len(runs) == 3 and "09:00:00" in runs[0]["local"]
    assert (
        await client.post(f"{BASE}/triggers/schedule-preview", json={"config": {"scheduleType": "cron", "cronExpression": "x"}})
    ).status_code == 422

    types = {e["type"]: e for e in (await client.get(f"{BASE}/triggers/event-types")).json()}
    assert set(types) >= {
        "workflow.execution.completed",
        "workflow.execution.failed",
        "agent.execution.completed",
        "approval.completed",
        "knowledge_base.processing.completed",
    }
    assert "execution_id" in types["workflow.execution.completed"]["payloadSchema"]["properties"]


async def test_tenant_isolation(client, make_tenant, as_tenant):
    wf = await create_workflow(client, basic_definition())
    trig = await create_trigger(client, wf["id"], "webhook", "A hook", {"authMode": "secret"})
    sched = await create_trigger(client, wf["id"], "schedule", "A sched", CRON)

    tenant_b, user_b, role_b = await make_tenant("tenant-b", "b@example.com")
    as_tenant(tenant_b, user_b, role_b)
    assert (await client.get(f"{BASE}/triggers")).json() == []
    for path, method in [
        (f"{BASE}/triggers/{trig['id']}", "get"),
        (f"{BASE}/triggers/{trig['id']}/runs", "get"),
        (f"{BASE}/triggers/{trig['id']}/deliveries", "get"),
        (f"{BASE}/triggers/{sched['id']}/pause", "post"),
        (f"{BASE}/triggers/{trig['id']}/rotate-secret", "post"),
        (f"{BASE}/triggers/{trig['id']}", "delete"),
    ]:
        assert (await getattr(client, method)(path)).status_code == 404, path
    assert (await client.patch(f"{BASE}/triggers/{trig['id']}", json={"name": "pwn"})).status_code == 404
    r = await client.post(
        f"{BASE}/triggers", json={"workflowId": wf["id"], "type": "webhook", "name": "x", "config": {}}
    )
    assert r.status_code == 404  # cannot attach a trigger to another tenant's workflow


async def test_rbac(client, db_session, make_tenant, as_tenant):
    wf = await create_workflow(client, basic_definition())
    trig = await create_trigger(client, wf["id"], "webhook", "hook", {"authMode": "secret"})

    # Viewer: read only. (Same tenant: reuse the owner's tenant id via a new member.)
    from app.models.identity import Membership, MembershipStatus, Role, User

    async with db_session() as s:
        tenant_id = (await s.execute(select(WorkflowTrigger.tenant_id))).scalars().first()
        roles = {r.name: r.id for r in (await s.execute(select(Role).where(Role.tenant_id.is_(None)))).scalars()}
        users = {}
        for role in ("viewer", "member"):
            u = User(email=f"{role}@example.com", password_hash="x", is_active=True, is_verified=True)
            s.add(u)
            await s.flush()
            s.add(Membership(tenant_id=tenant_id, user_id=u.id, role_id=roles[role], status=MembershipStatus.active))
            users[role] = u.id
        await s.commit()

    as_tenant(tenant_id, users["viewer"], roles["viewer"])
    assert (await client.get(f"{BASE}/triggers")).status_code == 200
    assert (await client.get(f"{BASE}/triggers/{trig['id']}/deliveries")).status_code == 200
    for method, path, body in [
        ("post", f"{BASE}/triggers", {"workflowId": wf["id"], "type": "webhook", "name": "n", "config": {}}),
        ("patch", f"{BASE}/triggers/{trig['id']}", {"name": "n"}),
        ("post", f"{BASE}/triggers/{trig['id']}/disable", None),
        ("post", f"{BASE}/triggers/{trig['id']}/rotate-secret", None),
        ("delete", f"{BASE}/triggers/{trig['id']}", None),
    ]:
        kwargs = {"json": body} if body is not None else {}
        assert (await getattr(client, method)(path, **kwargs)).status_code == 403, (method, path)

    # Member: can create/update, but not delete or rotate secrets.
    as_tenant(tenant_id, users["member"], roles["member"])
    assert (await client.post(f"{BASE}/triggers", json={"workflowId": wf["id"], "type": "webhook", "name": "m", "config": {}})).status_code == 201
    assert (await client.post(f"{BASE}/triggers/{trig['id']}/disable")).status_code == 200
    assert (await client.post(f"{BASE}/triggers/{trig['id']}/rotate-secret")).status_code == 403
    assert (await client.delete(f"{BASE}/triggers/{trig['id']}")).status_code == 403


async def test_publish_syncs_trigger_nodes_and_preserves_operator_state(client, db_session):
    definition = basic_definition([schedule_node(), webhook_node(authMode="secret")])
    wf = await create_workflow(client, definition)
    triggers = (await client.get(f"{BASE}/triggers", params={"workflow_id": wf["id"]})).json()
    by_type = {t["type"]: t for t in triggers}
    assert set(by_type) == {"schedule", "webhook"}
    assert all(t["source"] == "node" and t["state"] == "active" for t in triggers)
    assert by_type["schedule"]["nextRunAt"] and by_type["webhook"]["webhook"]["path"].startswith("/api/v1/hooks/wh_")
    assert by_type["webhook"]["webhook"]["hasSecret"] is True

    # Node-owned triggers: structure comes from the builder.
    sid = by_type["schedule"]["id"]
    assert (await client.patch(f"{BASE}/triggers/{sid}", json={"name": "x"})).status_code == 409
    assert (await client.delete(f"{BASE}/triggers/{sid}")).status_code == 409
    assert (await client.post(f"{BASE}/triggers/{sid}/pause")).status_code == 200

    # Republish with a changed schedule: id + operator state survive, config/next-run update.
    new_def = basic_definition([schedule_node(cronExpression="15 6 * * *"), webhook_node(authMode="secret")])
    await client.put(f"{BASE}/workflows/{wf['id']}/definition", json={"definition": new_def})
    assert (await client.post(f"{BASE}/workflows/{wf['id']}/publish")).status_code == 200
    again = {t["type"]: t for t in (await client.get(f"{BASE}/triggers", params={"workflow_id": wf["id"]})).json()}
    assert again["schedule"]["id"] == sid and again["schedule"]["state"] == "paused"
    assert again["schedule"]["config"]["cronExpression"] == "15 6 * * *"
    assert again["webhook"]["webhook"]["publicId"] == by_type["webhook"]["webhook"]["publicId"]

    # Removing the nodes disables (never silently keeps firing) the triggers.
    await client.put(f"{BASE}/workflows/{wf['id']}/definition", json={"definition": basic_definition()})
    assert (await client.post(f"{BASE}/workflows/{wf['id']}/publish")).status_code == 200
    final = (await client.get(f"{BASE}/triggers", params={"workflow_id": wf["id"]})).json()
    assert {t["state"] for t in final} == {"disabled", "paused"} or all(
        t["state"] in ("disabled", "paused") for t in final
    )
    assert next(t for t in final if t["type"] == "webhook")["disabledReason"] == "node_removed"


async def test_publish_rejects_invalid_trigger_config_and_wiring(client):
    wf = await create_workflow(client, None, publish=False)

    async def attempt(definition):
        await client.put(f"{BASE}/workflows/{wf['id']}/definition", json={"definition": definition})
        return await client.post(f"{BASE}/workflows/{wf['id']}/publish")

    r = await attempt(basic_definition([schedule_node(cronExpression="nope")]))
    assert r.status_code == 422
    assert any(e["code"] == "invalid_config" and e["nodeId"] == "sched_1" for e in r.json()["detail"]["errors"])

    r = await attempt(basic_definition([schedule_node(timezone="Mars/Olympus")]))
    assert r.status_code == 422

    r = await attempt(basic_definition([webhook_node(allowedMethods=["TRACE"])]))
    assert r.status_code == 422

    r = await attempt(basic_definition([webhook_node(payloadSchema={"type": "bogus"})]))
    assert r.status_code == 422

    connected = basic_definition([webhook_node()])
    connected["edges"].append({"id": "e2", "source": "hook_1", "target": "output_1"})
    r = await attempt(connected)
    assert r.status_code == 422
    assert any(e["code"] == "trigger_node_connected" for e in r.json()["detail"]["errors"])

    ok = await attempt(basic_definition([schedule_node(), webhook_node()]))
    assert ok.status_code == 200

    # Draft validation endpoint surfaces the same problems before publishing.
    await client.put(f"{BASE}/workflows/{wf['id']}/definition", json={"definition": basic_definition([schedule_node(cronExpression="x")])})
    v = (await client.post(f"{BASE}/workflows/{wf['id']}/validate")).json()
    assert v["valid"] is False and v["errors"][0]["code"] == "invalid_config"


async def test_trigger_nodes_do_not_run_as_execution_nodes(client, db_session):
    """Declarations are compiled out: no node rows, manual trigger stays the entry."""
    from unittest.mock import patch

    from app.workers.workflow_jobs import process_workflow_execution_job

    wf = await create_workflow(client, basic_definition([schedule_node(), webhook_node()]))
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job"):
        ex = (await client.post(f"{BASE}/workflows/{wf['id']}/execute", json={"input_data": {"a": 1}})).json()
    with patch("app.workers.workflow_jobs.AsyncSessionLocal", new=db_session):
        await process_workflow_execution_job({"worker_id": "t"}, ex["id"], (await _tenant(db_session)))
    detail = (await client.get(f"{BASE}/executions/{ex['id']}")).json()
    assert detail["status"] == "completed"
    assert {n["nodeType"] for n in detail["nodeExecutions"]} == {"manual_trigger", "output"}


async def _tenant(db_session) -> str:
    async with db_session() as s:
        return str((await s.execute(select(WorkflowTrigger.tenant_id))).scalars().first())
