"""Human approval: pause/resume, lifecycle, RBAC, concurrency, expiry."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.core.tenant_context import TenantContext
from app.models.approval import (
    ApprovalEvent,
    ApprovalRequest,
    WorkflowCheckpoint,
)
from app.models.identity import AuditLog, MembershipStatus
from app.models.workflow import ExecutionStatus, WorkflowExecution
from app.services import approval_service as svc
from app.services.approval_service import ApprovalError, expire_due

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


async def _decide(client, approval_id, action, comment=None):
    with patch_resume_enqueue() as enq:
        r = await client.post(f"{BASE}/approvals/{approval_id}/{action}", json={"comment": comment})
    return r, enq


async def _checkpoint_count(db_session, execution_id):
    async with db_session() as s:
        return (
            await s.execute(
                select(func.count()).select_from(WorkflowCheckpoint).where(
                    WorkflowCheckpoint.execution_id == uuid.UUID(execution_id)
                )
            )
        ).scalar_one()


async def _execution(client, execution_id):
    return (await client.get(f"{BASE}/executions/{execution_id}")).json()


# ---------------------------------------------------------------- lifecycle


async def test_workflow_pauses_and_persists_request(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    detail = await _execution(client, ex["id"])
    nodes = {n["nodeId"]: n["status"] for n in detail["nodeExecutions"]}
    assert nodes == {"t": "completed", "appr": "waiting"}  # nothing after the approval ran
    assert detail["completedAt"] is None

    ap = await get_approval(db_session, ex["id"])
    assert ap.status == "pending" and ap.node_id == "appr" and ap.workflow_id == uuid.UUID(wf["id"])
    assert ap.title == "Approve invoice-42" and ap.description == "Please review invoice-42"
    assert ap.requested_by is not None and ap.created_at is not None
    # Context: only the listed paths, secrets masked.
    assert ap.context == {"input.item": "invoice-42", "input.api_key": "***"}
    assert await _checkpoint_count(db_session, ex["id"]) > 0  # durable checkpoint in PostgreSQL

    listing = (await client.get(f"{BASE}/approvals")).json()
    assert [i["id"] for i in listing["items"]] == [str(ap.id)]
    assert listing["items"][0]["canDecide"] is True and listing["items"][0]["workflowName"] == "Approval WF"


async def test_approve_resumes_along_approved_path(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])

    r, enq = await _decide(client, ap.id, "approve", "looks good")
    assert r.status_code == 200 and r.json()["final"] is True
    assert r.json()["approval"]["status"] == "approved"
    enq.assert_awaited_once()
    assert enq.await_args.kwargs["job_id"] == f"wfresume:{ap.id}"
    assert (await _execution(client, ex["id"]))["status"] == "queued"

    await run_job(db_session, ex["id"])
    detail = await _execution(client, ex["id"])
    assert detail["status"] == "completed"
    assert detail["outputData"] == {"result": "went-approved"}
    nodes = {n["nodeId"]: n["status"] for n in detail["nodeExecutions"]}
    assert nodes == {"t": "completed", "appr": "completed", "ok": "completed", "no": "skipped"}
    appr_out = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "appr")["outputData"]
    assert appr_out["decision"] == "approved" and appr_out["comment"] == "looks good"
    assert await _checkpoint_count(db_session, ex["id"]) == 0  # cleaned up on completion

    final = await get_approval(db_session, ex["id"])
    assert final.status == "approved" and final.decided_at and final.decision_comment == "looks good"


async def test_reject_resumes_along_rejected_path(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    r, _ = await _decide(client, ap.id, "reject", "no way")
    assert r.status_code == 200 and r.json()["approval"]["status"] == "rejected"
    await run_job(db_session, ex["id"])
    detail = await _execution(client, ex["id"])
    assert detail["status"] == "completed" and detail["outputData"] == {"result": "went-rejected"}


async def test_resume_does_not_rerun_earlier_nodes_or_duplicate_request(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    await _decide(client, ap.id, "approve")
    await run_job(db_session, ex["id"])
    events = (await client.get(f"{BASE}/executions/{ex['id']}/events")).json()
    items = events["items"] if isinstance(events, dict) else events
    started = [e["nodeId"] for e in items if e["eventType"] == "node_started"]
    assert started.count("t") == 1 and started.count("appr") == 1  # trigger not re-run; node row reused
    assert any(e["eventType"] == "node_resumed" and e["nodeId"] == "appr" for e in items)
    async with db_session() as s:
        n = (await s.execute(select(func.count()).select_from(ApprovalRequest))).scalar_one()
    assert n == 1


async def test_duplicate_job_while_waiting_is_noop_and_no_second_request(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    await run_job(db_session, ex["id"])  # duplicate delivery of the first job
    await run_job(db_session, ex["id"])
    assert (await _execution(client, ex["id"]))["status"] == "waiting_approval"
    async with db_session() as s:
        assert (await s.execute(select(func.count()).select_from(ApprovalRequest))).scalar_one() == 1


async def test_duplicate_and_late_decisions_rejected(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    first, enq1 = await _decide(client, ap.id, "approve")
    second, enq2 = await _decide(client, ap.id, "approve")
    third, _ = await _decide(client, ap.id, "reject")
    assert first.status_code == 200
    assert second.status_code == 409 and third.status_code == 409
    enq2.assert_not_awaited()  # no duplicate resume
    await run_job(db_session, ex["id"])
    await run_job(db_session, ex["id"])  # duplicate resume job: no-op on a completed run
    detail = await _execution(client, ex["id"])
    assert detail["status"] == "completed" and detail["outputData"] == {"result": "went-approved"}


async def test_concurrent_decisions_exactly_one_wins(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    tenant = await exec_tenant(db_session, ex["id"])
    u1, r1 = await add_member(db_session, tenant, "owner", "o1@example.com")
    u2, r2 = await add_member(db_session, tenant, "owner", "o2@example.com")

    async def attempt(user_id, role_id, decision):
        ctx = TenantContext(user_id, tenant, role_id, MembershipStatus.active)
        async with db_session() as s:
            try:
                out = await svc.decide(s, ctx, ap.id, decision, None)
                await s.commit()
                return ("ok", out.approval.status)
            except ApprovalError as exc:
                await s.rollback()
                return ("err", exc.status_code)

    results = await asyncio.gather(
        attempt(u1, r1, "approve"), attempt(u2, r2, "reject"), attempt(u1, r1, "approve")
    )
    assert sorted(r[0] for r in results).count("ok") == 1
    assert all(r == ("err", 409) for r in results if r[0] == "err")
    final = await get_approval(db_session, ex["id"])
    assert final.status in ("approved", "rejected")
    async with db_session() as s:
        decisions = (
            await s.execute(
                select(func.count()).select_from(ApprovalEvent).where(
                    ApprovalEvent.approval_id == ap.id, ApprovalEvent.event_type.in_(["approve", "reject"])
                )
            )
        ).scalar_one()
        resumed = (await s.execute(select(WorkflowExecution.status))).scalars().all()
    assert decisions == 1 and resumed == [ExecutionStatus.queued]


# ------------------------------------------------- restart / durability


async def test_worker_restart_while_pending_keeps_approval_and_resumes(client, db_session):
    from unittest.mock import patch

    from app.workers.workflow_jobs import on_worker_startup

    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    # "Restart" the worker: startup recovery must not touch a paused execution.
    with patch("app.workers.workflow_jobs.AdminSessionLocal", new=db_session):
        await on_worker_startup({"worker_id": "x"})
    assert (await _execution(client, ex["id"]))["status"] == "waiting_approval"
    assert (await get_approval(db_session, ex["id"])).status == "pending"
    assert await _checkpoint_count(db_session, ex["id"]) > 0

    # Approve after the restart; the resume loads state from PostgreSQL only.
    await _decide(client, ap.id, "approve")
    # Crash after the decision but before the job ran: recovery requeues it.
    from unittest.mock import AsyncMock

    redis = AsyncMock()
    with patch("app.workers.workflow_jobs.AdminSessionLocal", new=db_session):
        await on_worker_startup({"worker_id": "y", "redis": redis})
    redis.enqueue_job.assert_awaited_once()
    assert redis.enqueue_job.await_args.kwargs["_job_id"] == f"wfresume:{ap.id}"
    await run_job(db_session, ex["id"])
    assert (await _execution(client, ex["id"]))["outputData"] == {"result": "went-approved"}


# ------------------------------------------------------------ authorization


async def test_assignment_rbac_and_cross_tenant_isolation(client, db_session, as_tenant, make_tenant):
    wf = await publish(client, approval_definition(approverRoles=["admin"]))
    ex = await start(client, wf["id"])
    await run_job(db_session, ex["id"])
    ap = await get_approval(db_session, ex["id"])
    tenant = ap.tenant_id
    admin_u, admin_r = await add_member(db_session, tenant, "admin", "adm@example.com")
    member_u, member_r = await add_member(db_session, tenant, "member", "mem@example.com")
    viewer_u, viewer_r = await add_member(db_session, tenant, "viewer", "vw@example.com")
    assert ap.assigned_roles == ["admin"]

    # Member holds approval:decide but is not in the assigned group: invisible.
    as_tenant(tenant, member_u, member_r)
    assert (await client.get(f"{BASE}/approvals/{ap.id}")).status_code == 404
    assert (await client.get(f"{BASE}/approvals")).json()["items"] == []
    r, _ = await _decide(client, ap.id, "approve")
    assert r.status_code == 404

    # Viewer has no approval permissions at all.
    as_tenant(tenant, viewer_u, viewer_r)
    assert (await client.get(f"{BASE}/approvals")).status_code == 403
    r, _ = await _decide(client, ap.id, "approve")
    assert r.status_code == 403

    # Other tenant: indistinguishable from "does not exist".
    tenant_b, user_b, role_b = await make_tenant("tenant-b", "b@example.com")
    as_tenant(tenant_b, user_b, role_b)
    assert (await client.get(f"{BASE}/approvals")).json()["items"] == []
    assert (await client.get(f"{BASE}/approvals/{ap.id}")).status_code == 404
    for action in ("approve", "reject", "cancel"):
        r, _ = await _decide(client, ap.id, action)
        assert r.status_code == 404, action
    assert (await client.post(f"{BASE}/approvals/{ap.id}/comments", json={"comment": "x"})).status_code == 404

    # Admin in the assigned group may decide.
    as_tenant(tenant, admin_u, admin_r)
    listing = (await client.get(f"{BASE}/approvals", params={"scope": "group"})).json()
    assert [i["id"] for i in listing["items"]] == [str(ap.id)]
    r, _ = await _decide(client, ap.id, "approve")
    assert r.status_code == 200
    assert (await get_approval(db_session, ex["id"])).decided_by == admin_u


async def test_assigned_user_scope_and_non_assigned_member_blocked(client, db_session, as_tenant):
    tenant_probe = None
    wf = await publish(client, approval_definition())
    ex0 = await start(client, wf["id"])
    tenant = await exec_tenant(db_session, ex0["id"])
    alice, alice_r = await add_member(db_session, tenant, "member", "alice@example.com")
    bob, bob_r = await add_member(db_session, tenant, "member", "bob@example.com")
    wf2 = await publish(client, approval_definition(assigneeUserIds=[str(alice)]), name="Assigned WF")
    ex = await start(client, wf2["id"])
    await run_job(db_session, ex["id"])
    ap = await get_approval(db_session, ex["id"])

    as_tenant(tenant, alice, alice_r)
    assert [i["id"] for i in (await client.get(f"{BASE}/approvals", params={"scope": "assigned"})).json()["items"]] == [str(ap.id)]
    as_tenant(tenant, bob, bob_r)
    assert (await client.get(f"{BASE}/approvals", params={"scope": "assigned"})).json()["items"] == []
    r, _ = await _decide(client, ap.id, "approve")
    assert r.status_code == 404
    as_tenant(tenant, alice, alice_r)
    r, _ = await _decide(client, ap.id, "approve")
    assert r.status_code == 200 and tenant_probe is None


async def test_self_approval_restriction(client, db_session, as_tenant):
    wf, ex = await pause_at_approval(client, db_session, approval_definition(allowSelfApproval=False))
    ap = await get_approval(db_session, ex["id"])
    r, _ = await _decide(client, ap.id, "approve")  # requester == current user
    assert r.status_code == 403 and "Self-approval" in r.json()["detail"]
    listed = (await client.get(f"{BASE}/approvals")).json()["items"][0]
    assert listed["canDecide"] is False and "Self-approval" in listed["blockedReason"]
    other, other_r = await add_member(db_session, ap.tenant_id, "owner", "other-owner@example.com")
    as_tenant(ap.tenant_id, other, other_r)
    r, _ = await _decide(client, ap.id, "approve")
    assert r.status_code == 200


async def test_multi_approver_policy(client, db_session, as_tenant):
    wf = await publish(client, approval_definition())
    ex0 = await start(client, wf["id"])
    tenant = await exec_tenant(db_session, ex0["id"])
    a, a_r = await add_member(db_session, tenant, "member", "a@example.com")
    b, b_r = await add_member(db_session, tenant, "member", "b@example.com")
    wf2 = await publish(
        client, approval_definition(assigneeUserIds=[str(a), str(b)], requiredApprovals=2), name="Quorum"
    )
    ex = await start(client, wf2["id"])
    await run_job(db_session, ex["id"])
    ap = await get_approval(db_session, ex["id"])

    as_tenant(tenant, a, a_r)
    first, enq = await _decide(client, ap.id, "approve")
    assert first.json()["final"] is False and first.json()["approval"]["approvalsReceived"] == 1
    enq.assert_not_awaited()
    assert (await _execution(client, ex["id"]))["status"] == "waiting_approval"
    again, _ = await _decide(client, ap.id, "approve")
    assert again.status_code == 409  # one vote per user
    as_tenant(tenant, b, b_r)
    second, enq2 = await _decide(client, ap.id, "approve")
    assert second.json()["final"] is True and second.json()["approval"]["status"] == "approved"
    enq2.assert_awaited_once()

    # Any rejection vetoes.
    ex3 = await start(client, wf2["id"])
    await run_job(db_session, ex3["id"])
    ap3 = await get_approval(db_session, ex3["id"])
    as_tenant(tenant, a, a_r)
    rej, _ = await _decide(client, ap3.id, "reject", "no")
    assert rej.json()["final"] is True and rej.json()["approval"]["status"] == "rejected"


async def test_invalid_requests(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    assert (await client.post(f"{BASE}/approvals/{uuid.uuid4()}/approve", json={})).status_code == 404
    assert (await client.post(f"{BASE}/approvals/{ap.id}/approve", json={"comment": "x" * 6000})).status_code == 422
    assert (await client.post(f"{BASE}/approvals/{ap.id}/comments", json={"comment": ""})).status_code == 422
    assert (await client.post(f"{BASE}/approvals/not-a-uuid/approve", json={})).status_code == 422
    assert (await get_approval(db_session, ex["id"])).status == "pending"


# ----------------------------------------------------------- comments/audit


async def test_comments_history_and_audit_log(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    c = await client.post(f"{BASE}/approvals/{ap.id}/comments", json={"comment": "checking with finance"})
    assert c.status_code == 201
    await _decide(client, ap.id, "approve", "ok")
    detail = (await client.get(f"{BASE}/approvals/{ap.id}")).json()
    assert [e["eventType"] for e in detail["events"]] == ["created", "comment", "approve"]
    assert detail["events"][1]["comment"] == "checking with finance" and detail["events"][2]["user"]["email"]
    assert detail["status"] == "approved" and detail["decisionComment"] == "ok"
    assert detail["context"]["input.api_key"] == "***"
    assert "input" not in detail and "inputData" not in detail  # no raw execution data
    async with db_session() as s:
        actions = [a.action for a in (await s.execute(select(AuditLog).order_by(AuditLog.created_at))).scalars()]
    assert {"approval.requested", "approval.commented", "approval.approved"} <= set(actions)


# ------------------------------------------------------------ cancellation


async def test_cancel_by_requester_cancels_execution(client, db_session, as_tenant):
    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    other, other_r = await add_member(db_session, ap.tenant_id, "member", "mem2@example.com")
    owner_ctx = None
    as_tenant(ap.tenant_id, other, other_r)
    r, _ = await _decide(client, ap.id, "cancel")  # not requester, no approval:manage
    assert r.status_code == 403 and owner_ctx is None

    async with db_session() as s:
        requester = (await s.execute(select(ApprovalRequest.requested_by).where(ApprovalRequest.id == ap.id))).scalar_one()
        from app.models.identity import Membership

        role_id = (await s.execute(select(Membership.role_id).where(Membership.user_id == requester))).scalar_one()
    as_tenant(ap.tenant_id, requester, role_id)
    r, _ = await _decide(client, ap.id, "cancel", "not needed")
    assert r.status_code == 200 and r.json()["approval"]["status"] == "cancelled"
    detail = await _execution(client, ex["id"])
    assert detail["status"] == "cancelled"
    assert await _checkpoint_count(db_session, ex["id"]) == 0
    late, _ = await _decide(client, ap.id, "approve")
    assert late.status_code == 409
    again, _ = await _decide(client, ap.id, "cancel")
    assert again.status_code == 409


async def test_cancelling_the_execution_cancels_pending_approval(client, db_session):
    wf, ex = await pause_at_approval(client, db_session)
    r = await client.post(f"{BASE}/executions/{ex['id']}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert (await get_approval(db_session, ex["id"])).status == "cancelled"
    assert await _checkpoint_count(db_session, ex["id"]) == 0


# ------------------------------------------------------------------ expiry


async def _make_overdue(db_session, approval_id):
    async with db_session() as s:
        await s.execute(
            update(ApprovalRequest)
            .where(ApprovalRequest.id == approval_id)
            .values(due_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await s.commit()


async def test_expiry_resumes_rejected_path(client, db_session):
    wf, ex = await pause_at_approval(client, db_session, approval_definition(timeoutHours=1))
    ap = await get_approval(db_session, ex["id"])
    assert ap.due_at is not None
    assert await expire_due() == 0  # not due yet
    await _make_overdue(db_session, ap.id)
    with patch_resume_enqueue() as enq:
        assert await expire_due() == 1
        assert await expire_due() == 0  # idempotent
    enq.assert_awaited_once()
    assert (await get_approval(db_session, ex["id"])).status == "expired"
    late, _ = await _decide(client, ap.id, "approve")
    assert late.status_code == 409
    await run_job(db_session, ex["id"])
    detail = await _execution(client, ex["id"])
    assert detail["status"] == "completed" and detail["outputData"] == {"result": "went-rejected"}
    appr = next(n for n in detail["nodeExecutions"] if n["nodeId"] == "appr")
    assert appr["outputData"]["decision"] == "expired"


async def test_expiry_can_fail_the_execution(client, db_session):
    wf, ex = await pause_at_approval(client, db_session, approval_definition(timeoutHours=1, onExpire="fail"))
    ap = await get_approval(db_session, ex["id"])
    await _make_overdue(db_session, ap.id)
    with patch_resume_enqueue() as enq:
        await expire_due()
    enq.assert_not_awaited()
    detail = await _execution(client, ex["id"])
    assert detail["status"] == "failed" and "expired" in detail["errorMessage"]
    assert await _checkpoint_count(db_session, ex["id"]) == 0


async def test_decision_after_due_date_is_rejected_even_before_expiry_job(client, db_session):
    wf, ex = await pause_at_approval(client, db_session, approval_definition(timeoutHours=1))
    ap = await get_approval(db_session, ex["id"])
    await _make_overdue(db_session, ap.id)
    r, _ = await _decide(client, ap.id, "approve")
    assert r.status_code == 409 and "expired" in r.json()["detail"]


# ------------------------------------------------------- publish validation


async def test_publish_validates_approval_config(client):
    wf = (await client.post(f"{BASE}/workflows", json={"name": "bad"})).json()
    for bad in (
        {"requiredApprovals": 0},
        {"timeoutHours": -1},
        {"onExpire": "explode"},
        {"assigneeUserIds": ["not-a-uuid"]},
        {"contextFields": ["secrets.db_password"]},
        {"assigneeUserIds": [str(uuid.uuid4())], "requiredApprovals": 2},
    ):
        await client.put(f"{BASE}/workflows/{wf['id']}/definition", json={"definition": approval_definition(**bad)})
        r = await client.post(f"{BASE}/workflows/{wf['id']}/publish")
        assert r.status_code == 422, bad
        assert any(e["code"] == "invalid_config" and e["nodeId"] == "appr" for e in r.json()["detail"]["errors"])
    await client.put(f"{BASE}/workflows/{wf['id']}/definition", json={"definition": approval_definition()})
    assert (await client.post(f"{BASE}/workflows/{wf['id']}/publish")).status_code == 200


async def test_rls_isolates_approval_and_checkpoint_tables(client, db_session, app_role_sessionmaker):
    """With the restricted app role, no tenant context => no rows; the right
    context => only that tenant's rows; another tenant's context => none."""
    from sqlalchemy import text

    wf, ex = await pause_at_approval(client, db_session)
    ap = await get_approval(db_session, ex["id"])
    tables = [
        "approval_requests",
        "approval_events",
        "notification_outbox",
        "workflow_checkpoints",
        "workflow_checkpoint_blobs",
        "workflow_checkpoint_writes",
    ]
    async with app_role_sessionmaker() as s:
        for t in tables:
            assert (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one() == 0, t
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(ap.tenant_id)})
        for t in tables:
            assert (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one() > 0, t
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(uuid.uuid4())})
        for t in tables:
            assert (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one() == 0, t


async def test_full_flow_under_the_rls_enforced_app_role(client, db_session, app_role_sessionmaker):
    """Everything above runs with the admin role (RLS bypassed). This runs the
    API, the worker pause/resume and the approval decision through the
    restricted `agentsphere_app` role, exactly like production: it guards the
    "commit clears the tenant context, then read-after-commit" class of bug
    that returned 500 from POST /workflows/{id}/execute."""
    from fastapi import Depends
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession
    from unittest.mock import patch

    from app.core.database import get_db
    from app.core.tenant_context import get_tenant_context
    from app.main import app
    from app.models.identity import Membership

    wf = await publish(client, approval_definition())
    async with db_session() as s:
        m = (await s.execute(select(Membership))).scalars().first()
    tenant_id, user_id, role_id = m.tenant_id, m.user_id, m.role_id

    async def app_db():
        async with app_role_sessionmaker() as session:
            yield session

    async def tenant_dep(db: AsyncSession = Depends(get_db)) -> TenantContext:
        await db.execute(
            text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant_id)}
        )
        return TenantContext(user_id, tenant_id, role_id, MembershipStatus.active)

    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = app_db
    app.dependency_overrides[get_tenant_context] = tenant_dep
    try:
        ex = await start(client, wf["id"])  # POST /execute under RLS (was a 500)
        assert ex["status"] == "queued"

        with patch("app.workers.workflow_jobs.AsyncSessionLocal", new=app_role_sessionmaker):
            from app.workers.workflow_jobs import process_workflow_execution_job

            await process_workflow_execution_job({"worker_id": "t"}, ex["id"], str(tenant_id))
        assert (await _execution(client, ex["id"]))["status"] == "waiting_approval"

        listing = (await client.get(f"{BASE}/approvals")).json()
        assert len(listing["items"]) == 1
        aid = listing["items"][0]["id"]
        detail = (await client.get(f"{BASE}/approvals/{aid}")).json()
        assert detail["context"]["input.api_key"] == "***"
        r, _ = await _decide(client, aid, "approve", "rls ok")
        assert r.status_code == 200, r.text

        with patch("app.workers.workflow_jobs.AsyncSessionLocal", new=app_role_sessionmaker):
            await process_workflow_execution_job({"worker_id": "t"}, ex["id"], str(tenant_id))
        done = await _execution(client, ex["id"])
        assert done["status"] == "completed" and done["outputData"] == {"result": "went-approved"}

        # cancel + retry endpoints (read-after-commit paths) under RLS
        ex2 = await start(client, wf["id"])
        assert (await client.post(f"{BASE}/executions/{ex2['id']}/cancel")).json()["status"] == "cancelled"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)
