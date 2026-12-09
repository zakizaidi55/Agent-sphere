"""Notifications (outbox -> in-app), expiring-soon warnings, event triggers."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from sqlalchemy import select, update

from app.models.approval import ApprovalRequest, Notification, NotificationOutbox
from app.models.workflow import WorkflowExecution
from app.services.approval_service import expire_due, notify_expiring_soon
from app.services.notifications import process_outbox
from app.workers.approval_jobs import approval_maintenance_job

from .approval_helpers import (
    BASE,
    add_member,
    approval_definition,
    exec_tenant,
    get_approval,
    pause_at_approval,
    patch_resume_enqueue,
    publish,
    run_job,
    start,
)
from .trigger_helpers import basic_definition, create_trigger, create_workflow, patch_enqueue


async def _notifs(db_session, user_id=None):
    async with db_session() as s:
        q = select(Notification)
        if user_id:
            q = q.where(Notification.user_id == user_id)
        return (await s.execute(q.order_by(Notification.created_at))).scalars().all()


async def test_request_notifies_assigned_users_and_roles_idempotently(client, db_session):
    wf0, ex0 = await pause_at_approval(client, db_session, approval_definition(approverRoles=["admin"]))
    ap = await get_approval(db_session, ex0["id"])
    tenant = ap.tenant_id
    admin_u, _ = await add_member(db_session, tenant, "admin", "adm@example.com")
    member_u, _ = await add_member(db_session, tenant, "member", "mem@example.com")
    assert await process_outbox() >= 1
    assert await process_outbox() == 0  # nothing left; no duplicates
    got = await _notifs(db_session)
    assert {n.user_id for n in got} == {admin_u}  # role-assigned: admins only
    n = got[0]
    assert n.type == "approval_requested" and "Approve invoice-42" in n.title
    assert n.link == f"/approvals/{ap.id}" and n.read_at is None
    assert (await _notifs(db_session, member_u)) == []


async def test_open_assignment_notifies_everyone_who_can_decide(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    admin_u, _ = await add_member(db_session, ap.tenant_id, "admin", "adm@example.com")
    member_u, _ = await add_member(db_session, ap.tenant_id, "member", "mem@example.com")
    viewer_u, _ = await add_member(db_session, ap.tenant_id, "viewer", "vw@example.com")
    await process_outbox()
    users = {n.user_id for n in await _notifs(db_session)}
    assert {admin_u, member_u} <= users and viewer_u not in users


async def test_decision_notifies_requester_not_decider_and_marks_read(client, db_session, as_tenant):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    approver, approver_r = await add_member(db_session, ap.tenant_id, "admin", "approver@example.com")
    await process_outbox()
    as_tenant(ap.tenant_id, approver, approver_r)
    with patch_resume_enqueue():
        r = await client.post(f"{BASE}/approvals/{ap.id}/reject", json={"comment": "too risky"})
    assert r.status_code == 200
    await process_outbox()
    requester_n = [n for n in await _notifs(db_session, ap.requested_by) if n.type == "approval_rejected"]
    assert len(requester_n) == 1 and requester_n[0].body == "too risky"
    assert not [n for n in await _notifs(db_session, approver) if n.type == "approval_rejected"]

    # API: only my notifications, unread count, mark read.
    as_tenant(ap.tenant_id, approver, approver_r)
    listing = (await client.get(f"{BASE}/notifications")).json()
    assert listing["unread"] == len(listing["items"]) >= 1
    first = listing["items"][0]["id"]
    assert (await client.post(f"{BASE}/notifications/{first}/read")).status_code == 204
    assert (await client.get(f"{BASE}/notifications")).json()["unread"] == listing["unread"] - 1
    assert (await client.post(f"{BASE}/notifications/read-all")).status_code == 204
    assert (await client.get(f"{BASE}/notifications")).json()["unread"] == 0
    assert (await client.post(f"{BASE}/notifications/{requester_n[0].id}/read")).status_code == 404  # not mine


async def test_notifications_are_tenant_isolated(client, db_session, as_tenant, make_tenant):
    wf, ex = await pause_at_approval(client, db_session)
    await process_outbox()
    tenant_b, user_b, role_b = await make_tenant("tenant-b", "b@example.com")
    as_tenant(tenant_b, user_b, role_b)
    assert (await client.get(f"{BASE}/notifications")).json() == {"items": [], "unread": 0}


async def test_expiring_soon_and_expired_notifications(client, db_session):
    wf, ex = await pause_at_approval(client, db_session, approval_definition(timeoutHours=0.5))
    ap = await get_approval(db_session, ex["id"])
    assert await notify_expiring_soon() == 1
    assert await notify_expiring_soon() == 0  # warned once
    async with db_session() as s:
        await s.execute(update(ApprovalRequest).where(ApprovalRequest.id == ap.id).values(due_at=datetime.now(UTC) - timedelta(minutes=1)))
        await s.commit()
    with patch_resume_enqueue():
        await expire_due()
    await process_outbox()
    types = [n.type for n in await _notifs(db_session)]
    assert "approval_expiring" in types and "approval_expired" in types and "approval_requested" in types


async def test_maintenance_job_runs_expiry_and_notifications(client, db_session):
    wf, ex = await pause_at_approval(client, db_session, approval_definition(timeoutHours=1))
    ap = await get_approval(db_session, ex["id"])
    async with db_session() as s:
        await s.execute(update(ApprovalRequest).where(ApprovalRequest.id == ap.id).values(due_at=datetime.now(UTC) - timedelta(seconds=5)))
        await s.commit()
    with patch_resume_enqueue():
        result = await approval_maintenance_job({})
    assert result["expired"] == 1 and result["outbox_processed"] >= 2
    assert (await get_approval(db_session, ex["id"])).status == "expired"


async def test_failing_channel_is_retried_then_given_up(client, db_session, monkeypatch):
    class Boom:
        name = "boom"

        async def deliver(self, session, notification):
            raise RuntimeError("smtp down")

    monkeypatch.setenv("NOTIFICATION_MAX_ATTEMPTS", "2")
    from app.core.config import get_settings

    get_settings.cache_clear()
    wf, ex = await pause_at_approval(client, db_session)
    with patch("app.services.notifications.CHANNELS", [Boom()]):
        await process_outbox()
        async with db_session() as s:
            row = (await s.execute(select(NotificationOutbox))).scalars().first()
            assert row.processed_at is None and row.attempts == 1 and "smtp down" in row.last_error
        await process_outbox()
    async with db_session() as s:
        row = (await s.execute(select(NotificationOutbox).order_by(NotificationOutbox.created_at))).scalars().first()
        assert row.attempts == 2 and row.processed_at is not None
    assert await _notifs(db_session) == []  # nothing half-delivered (savepoint rolled back)


async def test_approval_completed_event_triggers_workflow(client, db_session):
    """Milestone 10 integration: `approval.completed` is now really emitted."""
    wf, ex = await pause_at_approval(client, db_session)
    reactor = await create_workflow(client, basic_definition(), name="Reactor")
    await create_trigger(
        client, reactor["id"], "event", "on approval",
        {"eventType": "approval.completed", "filters": {"decision": "approved"}},
    )
    ap = await get_approval(db_session, ex["id"])
    with patch_resume_enqueue(), patch_enqueue() as trig_enqueue:
        r = await client.post(f"{BASE}/approvals/{ap.id}/approve", json={})
    assert r.status_code == 200
    trig_enqueue.assert_awaited_once()
    async with db_session() as s:
        execs = (await s.execute(select(WorkflowExecution).where(WorkflowExecution.workflow_id == __import__("uuid").UUID(reactor["id"])))).scalars().all()
    assert len(execs) == 1
    payload = execs[0].input_data["event"]["payload"]
    assert payload["decision"] == "approved" and payload["approval_id"] == str(ap.id)
    assert exec_tenant is not None and run_job is not None and start is not None and publish is not None
