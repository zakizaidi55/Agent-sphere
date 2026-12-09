from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.models.approval import ApprovalRequest
from app.models.identity import Membership, MembershipStatus, Role, User
from app.models.workflow import WorkflowExecution
from app.workers.workflow_jobs import process_workflow_execution_job

BASE = "/api/v1"


def approval_definition(**cfg) -> dict:
    config = {
        "title": "Approve {{ input.item }}",
        "instructions": "Please review {{ input.item }}",
        "approverRoles": [],
        "contextFields": ["input.item", "input.api_key"],
        **cfg,
    }
    return {
        "schemaVersion": 1,
        "nodes": [
            {"id": "t", "type": "manual_trigger", "name": "Start", "position": {"x": 0, "y": 0}, "config": {}},
            {"id": "appr", "type": "human_approval", "name": "Review", "position": {"x": 1, "y": 0}, "config": config},
            {"id": "ok", "type": "output", "name": "OK", "position": {"x": 2, "y": 0},
             "config": {"output_key": "result", "value": "went-approved"}},
            {"id": "no", "type": "output", "name": "NO", "position": {"x": 2, "y": 1},
             "config": {"output_key": "result", "value": "went-rejected"}},
        ],
        "edges": [
            {"id": "e1", "source": "t", "target": "appr"},
            {"id": "e2", "source": "appr", "sourceHandle": "approved", "target": "ok"},
            {"id": "e3", "source": "appr", "sourceHandle": "rejected", "target": "no"},
        ],
        "variables": {},
    }


async def publish(client, definition: dict, name="Approval WF") -> dict:
    wf = (await client.post(f"{BASE}/workflows", json={"name": name})).json()
    r = await client.put(f"{BASE}/workflows/{wf['id']}/definition", json={"definition": definition})
    assert r.status_code == 200, r.text
    r = await client.post(f"{BASE}/workflows/{wf['id']}/publish")
    assert r.status_code == 200, r.text
    return wf


async def start(client, wf_id: str, input_data: dict | None = None) -> dict:
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock()):
        r = await client.post(
            f"{BASE}/workflows/{wf_id}/execute",
            json={"input_data": input_data or {"item": "invoice-42", "api_key": "sk-secret"}},
        )
    assert r.status_code == 201, r.text
    return r.json()


async def run_job(db_session, execution_id: str) -> None:
    async with db_session() as s:
        ex = (await s.execute(select(WorkflowExecution).where(WorkflowExecution.id == uuid.UUID(execution_id)))).scalar_one()
        tenant = str(ex.tenant_id)
    with patch("app.workers.workflow_jobs.AsyncSessionLocal", new=db_session):
        await process_workflow_execution_job({"worker_id": "test"}, execution_id, tenant)


async def pause_at_approval(client, db_session, definition=None, **kwargs):
    """Publishes, starts and runs a workflow until it pauses at the approval."""
    wf = await publish(client, definition or approval_definition())
    ex = await start(client, wf["id"], **kwargs)
    await run_job(db_session, ex["id"])
    detail = (await client.get(f"{BASE}/executions/{ex['id']}")).json()
    assert detail["status"] == "waiting_approval", detail
    return wf, ex


async def get_approval(db_session, execution_id: str) -> ApprovalRequest:
    async with db_session() as s:
        return (
            await s.execute(select(ApprovalRequest).where(ApprovalRequest.execution_id == uuid.UUID(execution_id)))
        ).scalar_one()


async def add_member(db_session, tenant_id, role_name: str, email: str):
    async with db_session() as s:
        role = (await s.execute(select(Role).where(Role.tenant_id.is_(None), Role.name == role_name))).scalar_one()
        user = User(email=email, password_hash="x", is_active=True, is_verified=True)
        s.add(user)
        await s.flush()
        s.add(Membership(tenant_id=tenant_id, user_id=user.id, role_id=role.id, status=MembershipStatus.active))
        await s.commit()
        return user.id, role.id


async def exec_tenant(db_session, execution_id: str):
    async with db_session() as s:
        return (
            await s.execute(select(WorkflowExecution.tenant_id).where(WorkflowExecution.id == uuid.UUID(execution_id)))
        ).scalar_one()


def patch_resume_enqueue():
    return patch("app.workers.queue.enqueue_workflow_execution_job", new=AsyncMock())
