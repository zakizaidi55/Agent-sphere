"""Scheduler: durability, idempotency, multi-instance safety, recovery."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from sqlalchemy import select, update

from app.models.trigger import TriggerRun, WorkflowTrigger
from app.models.workflow import ExecutionStatus, WorkflowExecution
from app.services.trigger_scheduler import requeue_stranded_executions, run_scheduler_tick
from app.workers.workflow_jobs import process_workflow_execution_job

from .trigger_helpers import BASE, basic_definition, create_trigger, create_workflow, patch_enqueue


async def _trigger(db_session, trigger_id) -> WorkflowTrigger:
    async with db_session() as s:
        return (await s.execute(select(WorkflowTrigger).where(WorkflowTrigger.id == uuid.UUID(trigger_id)))).scalar_one()


async def _set_next(db_session, trigger_id, when: datetime):
    async with db_session() as s:
        await s.execute(
            update(WorkflowTrigger).where(WorkflowTrigger.id == uuid.UUID(trigger_id)).values(next_run_at=when)
        )
        await s.commit()


async def _runs(db_session, trigger_id):
    async with db_session() as s:
        return (
            await s.execute(select(TriggerRun).where(TriggerRun.trigger_id == uuid.UUID(trigger_id)))
        ).scalars().all()


async def _executions(db_session):
    async with db_session() as s:
        return (await s.execute(select(WorkflowExecution))).scalars().all()


async def _recurring(client, interval=60):
    wf = await create_workflow(client, basic_definition())
    return wf, await create_trigger(
        client, wf["id"], "schedule", "Every minute",
        {"scheduleType": "interval", "intervalSeconds": interval, "timezone": "UTC"},
    )


async def test_one_time_schedule_fires_once_and_completes(client, db_session):
    wf = await create_workflow(client, basic_definition())
    run_at = datetime.now(UTC) + timedelta(hours=1)
    trig = await create_trigger(
        client, wf["id"], "schedule", "Once",
        {"scheduleType": "once", "runAt": run_at.isoformat(), "timezone": "UTC", "inputData": {"who": "sched"}},
    )
    assert trig["nextRunAt"] is not None and trig["state"] == "active"

    with patch_enqueue() as enqueue:
        early = await run_scheduler_tick(now=run_at - timedelta(minutes=5))
        assert early.fired == 0
        result = await run_scheduler_tick(now=run_at + timedelta(seconds=20))
        again = await run_scheduler_tick(now=run_at + timedelta(minutes=5))
    assert result.fired == 1 and again.fired == 0
    enqueue.assert_awaited_once()

    row = await _trigger(db_session, trig["id"])
    assert row.state == "completed" and row.next_run_at is None
    assert row.last_run_status == "enqueued" and row.run_count == 1
    execs = await _executions(db_session)
    assert len(execs) == 1 and execs[0].metadata_json["trigger"]["type"] == "schedule"
    assert execs[0].input_data["who"] == "sched"
    assert execs[0].input_data["schedule"]["triggerId"] == trig["id"]


async def test_recurring_schedule_fires_each_slot_and_runs_end_to_end(client, db_session):
    wf, trig = await _recurring(client, 60)
    slot = datetime.fromisoformat(trig["nextRunAt"])
    with patch_enqueue():
        r1 = await run_scheduler_tick(now=slot + timedelta(seconds=1))
        r2 = await run_scheduler_tick(now=slot + timedelta(seconds=30))  # same slot: nothing new
        r3 = await run_scheduler_tick(now=slot + timedelta(seconds=61))
    assert (r1.fired, r2.fired, r3.fired) == (1, 0, 1)
    row = await _trigger(db_session, trig["id"])
    assert row.state == "active" and row.run_count == 2 and row.next_run_at > slot

    execution_id = (await _executions(db_session))[0]
    with patch("app.workers.workflow_jobs.AsyncSessionLocal", new=db_session):
        await process_workflow_execution_job(
            {"worker_id": "t"}, str(execution_id.id), str(execution_id.tenant_id)
        )
    detail = (await client.get(f"{BASE}/executions/{execution_id.id}")).json()
    assert detail["status"] == "completed"
    assert detail["outputData"]["result"] == "ok"


async def test_multiple_scheduler_instances_never_double_fire(client, db_session):
    wf, trig = await _recurring(client)
    slot = datetime.fromisoformat(trig["nextRunAt"])
    now = slot + timedelta(seconds=1)
    with patch_enqueue() as enqueue:
        results = await asyncio.gather(*(run_scheduler_tick(now=now) for _ in range(6)))
    assert sum(r.fired for r in results) == 1
    assert enqueue.await_count == 1
    assert len(await _executions(db_session)) == 1
    assert len(await _runs(db_session, trig["id"])) == 1


async def test_idempotency_key_blocks_refire_of_same_slot(client, db_session):
    """Even if next_run_at is rewound (e.g. a failover restoring stale
    state) the unique run key stops a second execution for the same slot."""
    wf, trig = await _recurring(client)
    slot = datetime.fromisoformat(trig["nextRunAt"])
    with patch_enqueue():
        await run_scheduler_tick(now=slot + timedelta(seconds=1))
        await _set_next(db_session, trig["id"], slot)
        await run_scheduler_tick(now=slot + timedelta(seconds=2))
    assert len(await _executions(db_session)) == 1
    assert len(await _runs(db_session, trig["id"])) == 1


async def test_restart_recovery_coalesces_missed_slots(client, db_session):
    wf, trig = await _recurring(client, 60)
    slot = datetime.fromisoformat(trig["nextRunAt"])
    # Scheduler was "down" for ~10 minutes (within the misfire grace).
    now = slot + timedelta(minutes=10)
    with patch_enqueue():
        r = await run_scheduler_tick(now=now)
    assert r.fired == 1  # one catch-up run, not ten
    row = await _trigger(db_session, trig["id"])
    assert row.next_run_at > now


async def test_misfire_beyond_grace_is_skipped_and_recorded(client, db_session):
    wf, trig = await _recurring(client, 60)
    slot = datetime.fromisoformat(trig["nextRunAt"])
    now = slot + timedelta(hours=5)
    with patch_enqueue() as enqueue:
        r = await run_scheduler_tick(now=now)
    assert r.skipped == 1 and r.fired == 0
    enqueue.assert_not_awaited()
    runs = await _runs(db_session, trig["id"])
    assert [x.status for x in runs] == ["skipped_misfire"]
    assert (await _trigger(db_session, trig["id"])).next_run_at > now


async def test_commit_then_crash_before_enqueue_is_recovered(client, db_session):
    wf, trig = await _recurring(client)
    slot = datetime.fromisoformat(trig["nextRunAt"])
    boom = AsyncMock(side_effect=ConnectionError("redis down"))
    with patch("app.services.trigger_dispatch.enqueue_workflow_execution_job", new=boom):
        r = await run_scheduler_tick(now=slot + timedelta(seconds=1))
    assert r.fired == 1  # durable: execution row exists even though enqueue failed
    execs = await _executions(db_session)
    assert len(execs) == 1 and execs[0].status == ExecutionStatus.queued

    ok = AsyncMock()
    with patch("app.services.trigger_dispatch.enqueue_workflow_execution_job", new=ok):
        # Not yet stranded.
        assert await requeue_stranded_executions(now=datetime.now(UTC)) == 0
        assert await requeue_stranded_executions(now=datetime.now(UTC) + timedelta(minutes=5)) == 1
    ok.assert_awaited_once()
    assert ok.await_args.kwargs["job_id"] == execs[0].queue_job_id  # deterministic job id


async def test_pause_resume_disable_enable(client, db_session):
    wf, trig = await _recurring(client)
    tid = trig["id"]
    slot = datetime.fromisoformat(trig["nextRunAt"])
    assert (await client.post(f"{BASE}/triggers/{tid}/pause")).json()["state"] == "paused"
    with patch_enqueue() as enqueue:
        r = await run_scheduler_tick(now=slot + timedelta(seconds=5))
    assert r.fired == 0
    enqueue.assert_not_awaited()

    assert (await client.post(f"{BASE}/triggers/{tid}/pause")).status_code == 409
    resumed = (await client.post(f"{BASE}/triggers/{tid}/resume")).json()
    assert resumed["state"] == "active"
    # Missed slot while paused is not replayed.
    assert datetime.fromisoformat(resumed["nextRunAt"]) > datetime.now(UTC)

    assert (await client.post(f"{BASE}/triggers/{tid}/disable")).json()["state"] == "disabled"
    assert (await client.post(f"{BASE}/triggers/{tid}/resume")).status_code == 409
    assert (await client.post(f"{BASE}/triggers/{tid}/enable")).json()["state"] == "active"


async def test_unpublished_workflow_fails_gracefully_then_auto_pauses(client, db_session, monkeypatch):
    monkeypatch.setenv("SCHEDULER_AUTO_PAUSE_AFTER_FAILURES", "2")
    from app.core.config import get_settings

    get_settings.cache_clear()
    wf = await create_workflow(client, basic_definition(), publish=False)
    trig = await create_trigger(
        client, wf["id"], "schedule", "Orphan",
        {"scheduleType": "interval", "intervalSeconds": 60, "timezone": "UTC"},
    )
    slot = datetime.fromisoformat(trig["nextRunAt"])
    with patch_enqueue() as enqueue:
        for i in range(2):
            r = await run_scheduler_tick(now=slot + timedelta(seconds=1 + 61 * i))
            assert r.failed == 1
    enqueue.assert_not_awaited()
    row = await _trigger(db_session, trig["id"])
    assert row.state == "paused" and row.disabled_reason == "auto_paused_failures"
    runs = await _runs(db_session, trig["id"])
    assert all(x.status == "failed" and "published" in x.error for x in runs)
    assert await _executions(db_session) == []


async def test_end_date_completes_schedule(client, db_session):
    wf = await create_workflow(client, basic_definition())
    end = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()
    trig = await create_trigger(
        client, wf["id"], "schedule", "Bounded",
        {"scheduleType": "cron", "cronExpression": "0 0 * * *", "timezone": "UTC", "endDate": end},
    )
    slot = datetime.fromisoformat(trig["nextRunAt"])
    with patch_enqueue():
        await run_scheduler_tick(now=slot + timedelta(seconds=1))
    row = await _trigger(db_session, trig["id"])
    assert row.state == "completed" and row.next_run_at is None


async def test_scheduled_execution_cannot_bypass_active_execution_limit(client, db_session, monkeypatch):
    monkeypatch.setenv("TRIGGER_MAX_ACTIVE_EXECUTIONS_PER_WORKFLOW", "1")
    from app.core.config import get_settings

    get_settings.cache_clear()
    wf, trig = await _recurring(client)
    slot = datetime.fromisoformat(trig["nextRunAt"])
    with patch_enqueue():
        a = await run_scheduler_tick(now=slot + timedelta(seconds=1))
        b = await run_scheduler_tick(now=slot + timedelta(seconds=62))
    assert a.fired == 1 and b.fired == 0 and b.skipped == 1
    assert len(await _executions(db_session)) == 1
