"""Workflow archive/unarchive and deletion of workflows that already have executions."""

import pytest
from sqlalchemy import select

from app.models.workflow import WorkflowExecution

from tests.approval_helpers import BASE, publish, run_job, start

pytestmark = pytest.mark.asyncio

DEFINITION = {"schemaVersion": 1, "nodes": [
    {"id": "t", "type": "manual_trigger", "name": "S", "position": {"x": 0, "y": 0}, "config": {}},
    {"id": "o", "type": "output", "name": "O", "position": {"x": 1, "y": 0}, "config": {"output_key": "r", "value": "ok"}}],
    "edges": [{"id": "e", "source": "t", "target": "o"}], "variables": {}}


async def test_archive_blocks_execution_and_unarchive_restores(client, db_session):
    wf = await publish(client, DEFINITION)
    r = await client.post(f"{BASE}/workflows/{wf['id']}/archive")
    assert r.status_code == 200 and r.json()["status"] == "archived"
    assert (await client.post(f"{BASE}/workflows/{wf['id']}/archive")).status_code == 409
    blocked = await client.post(f"{BASE}/workflows/{wf['id']}/execute", json={"input_data": {}})
    assert blocked.status_code == 400 and "published" in blocked.json()["detail"]
    # data is intact
    assert (await client.get(f"{BASE}/workflows/{wf['id']}")).json()["name"] == wf["name"]
    back = await client.post(f"{BASE}/workflows/{wf['id']}/unarchive")
    assert back.json()["status"] == "published"
    assert (await client.post(f"{BASE}/workflows/{wf['id']}/unarchive")).status_code == 409
    assert (await start(client, wf["id"], {}))["status"] == "queued"


async def test_unarchive_of_never_published_workflow_returns_to_draft(client):
    wf = (await client.post(f"{BASE}/workflows", json={"name": "never published"})).json()
    await client.post(f"{BASE}/workflows/{wf['id']}/archive")
    assert (await client.post(f"{BASE}/workflows/{wf['id']}/unarchive")).json()["status"] == "draft"


async def test_deleting_a_workflow_that_has_executions_succeeds(client, db_session):
    """Regression for the Milestone 8 bug: this used to return 500."""
    wf = await publish(client, DEFINITION)
    ex = await start(client, wf["id"], {})
    await run_job(db_session, ex["id"])
    assert (await client.delete(f"{BASE}/workflows/{wf['id']}")).status_code == 204
    assert (await client.get(f"{BASE}/workflows/{wf['id']}")).status_code == 404
    async with db_session() as s:
        assert (await s.execute(select(WorkflowExecution))).scalars().all() == []   # cascaded by the database


async def test_archive_requires_update_permission(client, db_session, as_tenant):
    from tests.approval_helpers import add_member
    from tests.billing_helpers import tenant_a_id

    wf = await publish(client, DEFINITION)
    tid = await tenant_a_id(db_session)
    viewer, vrole = await add_member(db_session, tid, "viewer", "viewer@lifecycle.example")
    as_tenant(tid, viewer, vrole)
    assert (await client.post(f"{BASE}/workflows/{wf['id']}/archive")).status_code == 403
