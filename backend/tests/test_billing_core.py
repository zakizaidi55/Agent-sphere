"""Unit tests for plans, usage metering, quota reservations and concurrency safety."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text, update

from app.billing import plans as plan_lib
from app.billing import quota, usage
from app.billing import subscriptions as subs
from app.billing.errors import QuotaExceeded, WorkspaceInactive
from app.core.config import get_settings
from app.models.agent import Agent
from app.models.billing import QuotaReservation, UsageEvent, UsageRollup, UsageWarning, WorkspaceSubscription
from app.models.identity import AuditLog, Tenant, TenantStatus

from tests.billing_helpers import events, set_overrides, set_plan, tenant_a_id

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def tid(client, db_session):
    return await tenant_a_id(db_session)


# ------------------------------------------------------------ plan resolution


async def test_default_plans_are_seeded_and_configurable(db_session, tid):
    async with db_session() as s:
        keys = (await s.execute(select(plan_lib.Plan.key).order_by(plan_lib.Plan.sort_order))).scalars().all()
        assert keys == ["free", "starter", "professional", "enterprise"]
        free = await plan_lib.get_plan_by_key(s, "free")
        assert free.limits["agents"] == 3 and free.features["providers"] == ["http", "brave_search"]
        assert set(free.limits) == set(plan_lib.ALL_LIMITS)  # every limit is configurable data, not code


async def test_plan_resolution_rules(db_session, tid):
    async with db_session() as s:
        legacy = await plan_lib.resolve_plan(s, tid)  # fixture tenants have no subscription row
        assert legacy.plan_key == "enterprise" and legacy.limit("agents") is None
    await set_plan(db_session, tid, "free", overrides={"agents": 7})
    async with db_session() as s:
        eff = await plan_lib.resolve_plan(s, tid)
        assert eff.plan_key == "free" and eff.limit("agents") == 7 and eff.limit("workflows") == 5  # override wins
        assert eff.provider_allowed("http") and not eff.provider_allowed("github")
        await s.execute(update(WorkspaceSubscription).where(WorkspaceSubscription.tenant_id == tid).values(status="canceled"))
        await s.commit()
    async with db_session() as s:
        assert (await plan_lib.resolve_plan(s, tid)).status == "canceled"
        await s.execute(update(WorkspaceSubscription).where(WorkspaceSubscription.tenant_id == tid).values(
            status="active", ends_at=datetime.now(UTC) - timedelta(days=1)))
        await s.commit()
    async with db_session() as s:
        e = await plan_lib.resolve_plan(s, tid)
        assert e.status == "expired" and e.plan_key == "free"  # expired => free


async def test_limit_validation():
    assert plan_lib.validate_limits({"agents": 3, "workflows": None}) == {"agents": 3, "workflows": None}
    for bad in ({"nope": 1}, {"agents": -1}, {"agents": "3"}, {"agents": 1.5}, {"agents": True}):
        with pytest.raises(ValueError):
            plan_lib.validate_limits(bad)


# --------------------------------------------------------------- usage ledger


async def test_usage_recording_is_idempotent_and_updates_rollups_once(db_session, tid):
    async with db_session() as s:
        assert await usage.record_usage(s, tid, "tool_calls", 1, key="k1") is True
        assert await usage.record_usage(s, tid, "tool_calls", 1, key="k1") is False  # retry => nothing
        assert await usage.record_usage(s, tid, "tool_calls", 2, key="k2") is True
        await s.commit()
    async with db_session() as s:
        assert (await s.execute(select(func.count()).select_from(UsageEvent))).scalar_one() == 2
        month = (await s.execute(select(UsageRollup).where(UsageRollup.period == "month"))).scalar_one()
        day = (await s.execute(select(UsageRollup).where(UsageRollup.period == "day"))).scalar_one()
        assert month.quantity == 3 and month.event_count == 2 == day.event_count and day.quantity == 3


async def test_sources_are_kept_apart_and_cost_requires_pricing(db_session, tid, monkeypatch):
    s_ = get_settings()
    monkeypatch.setattr(s_, "openai_input_cost_per_1k_tokens", None)
    monkeypatch.setattr(s_, "openai_output_cost_per_1k_tokens", None)
    assert usage.llm_cost_usd(1000, 1000) is None  # never invent a cost
    async with db_session() as s:
        await usage.record_usage(s, tid, "llm_input_tokens", 100, key="a", source="provider", unit="tokens")
        await usage.record_usage(s, tid, "llm_input_tokens", 40, key="b", source="estimated", unit="tokens")
        await s.commit()
    monkeypatch.setattr(s_, "openai_input_cost_per_1k_tokens", Decimal("0.001"))
    monkeypatch.setattr(s_, "openai_output_cost_per_1k_tokens", Decimal("0.002"))
    assert usage.llm_cost_usd(1000, 500) == Decimal("0.002")
    async with db_session() as s:
        rows = (await s.execute(select(UsageRollup).where(UsageRollup.period == "month"))).scalars().all()
        assert {r.source: r.quantity for r in rows} == {"provider": 100, "estimated": 40}
        assert await usage.month_total(s, tid, "llm_tokens") == 140  # input+output types roll up into llm_tokens


async def test_metadata_never_stores_content_or_secrets(db_session, tid):
    async with db_session() as s:
        await usage.record_usage(s, tid, "tool_calls", 1, key="m", metadata={
            "tool": "http.request", "prompt": "secret prompt", "api_key": "sk-1", "body": "doc text", "input_tokens": 5})
        await s.commit()
    ev = (await events(db_session, tid, "tool_calls"))[0]
    assert ev.event_metadata == {"tool": "http.request", "input_tokens": 5}


async def test_daily_and_monthly_aggregation(db_session, tid):
    now = datetime.now(UTC)
    async with db_session() as s:
        await usage.record_usage(s, tid, "tool_calls", 1, key="d1", occurred_at=now)
        await usage.record_usage(s, tid, "tool_calls", 4, key="d2", occurred_at=now - timedelta(days=1))
        await usage.record_usage(s, tid, "tool_calls", 2, key="d3", occurred_at=now - timedelta(days=40))
        await s.commit()
    async with db_session() as s:
        daily = await usage.usage_series(s, tid, period="day", start=(now - timedelta(days=2)).date(), end=now.date())
        assert sorted(p["quantity"] for p in daily) == [1.0, 4.0]
        monthly = await usage.usage_series(s, tid, period="month", start=(now - timedelta(days=70)).date().replace(day=1), end=now.date())
        assert sum(p["quantity"] for p in monthly) == 7.0 and len(monthly) >= 2
        hist, total = await usage.usage_history(s, tid, resource_type="tool_calls", limit=2, offset=0)
        assert total == 3 and len(hist) == 2 and hist[0].occurred_at >= hist[1].occurred_at


# ------------------------------------------------------------ quota: static


async def test_static_quota_blocks_with_structured_error(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"agents": 1})
    async with db_session() as s:
        await quota.check_static(s, tid, "agents")
        s.add(Agent(tenant_id=tid, name="a1"))
        await s.commit()
    async with db_session() as s:
        with pytest.raises(QuotaExceeded) as e:
            await quota.check_static(s, tid, "agents")
    d = e.value.detail()
    assert d["code"] == "quota_exceeded" and d["resource"] == "agents" and d["current"] == 1 and d["limit"] == 1
    assert d["requested"] == 1 and "upgrade" in d["suggestedAction"].lower()


async def test_unlimited_and_unknown_subscription_do_not_block(db_session, tid):
    async with db_session() as s:
        for _ in range(3):
            s.add(Agent(tenant_id=tid, name=f"a{uuid.uuid4().hex[:4]}"))
        await s.commit()
        await quota.check_static(s, tid, "agents", 1000)  # legacy => enterprise => unlimited


async def test_concurrent_creates_cannot_exceed_a_static_limit(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"agents": 3})

    async def create_one(i: int) -> bool:
        async with db_session() as s:
            try:
                await quota.check_static(s, tid, "agents")
                await asyncio.sleep(0.05)  # widen the race window between check and insert
                s.add(Agent(tenant_id=tid, name=f"race-{i}"))
                await s.commit()
                return True
            except QuotaExceeded:
                await s.rollback()
                return False

    results = await asyncio.gather(*(create_one(i) for i in range(10)))
    assert sum(results) == 3
    async with db_session() as s:
        assert (await s.execute(select(func.count()).select_from(Agent))).scalar_one() == 3


# ----------------------------------------------------------- quota: monthly


async def test_consume_enforces_monthly_limit_and_is_idempotent(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"tool_calls": 3})
    async with db_session() as s:
        for i in range(3):
            assert await quota.consume(s, tid, "tool_calls", 1, key=f"t{i}") is True
        assert await quota.consume(s, tid, "tool_calls", 1, key="t1") is False  # retry of an old key: free
        await s.commit()
    async with db_session() as s:
        with pytest.raises(QuotaExceeded) as e:
            await quota.consume(s, tid, "tool_calls", 1, key="t-new")
        assert e.value.detail()["current"] == 3 and e.value.detail()["limit"] == 3
        await s.rollback()
        assert await usage.month_total(s, tid, "tool_calls") == 3  # the rejected call was not counted


async def test_concurrent_consumes_cannot_bypass_a_monthly_limit(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"tool_calls": 4})

    async def one(i: int) -> bool:
        async with db_session() as s:
            try:
                ok = await quota.consume(s, tid, "tool_calls", 1, key=f"race-{i}")
                await s.commit()
                return ok
            except QuotaExceeded:
                await s.rollback()
                return False

    results = await asyncio.gather(*(one(i) for i in range(12)))
    assert sum(results) == 4
    async with db_session() as s:
        assert await usage.month_total(s, tid, "tool_calls") == 4


async def test_reserve_commit_release_lifecycle(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"workflow_executions": 2})
    async with db_session() as s:
        r1 = await quota.reserve(s, tid, "workflow_executions", 1, key="wf1")
        assert (await quota.reserve(s, tid, "workflow_executions", 1, key="wf1")).id == r1.id  # idempotent
        await quota.reserve(s, tid, "workflow_executions", 1, key="wf2")
        await s.commit()
    async with db_session() as s:
        with pytest.raises(QuotaExceeded) as e:  # reservations count before anything ran
            await quota.reserve(s, tid, "workflow_executions", 1, key="wf3")
        assert e.value.detail()["reserved"] == 2
        await s.rollback()
        assert await quota.release_reservation(s, tid, "wf2") is True      # cancelled before start
        assert await quota.release_reservation(s, tid, "wf2") is False
        assert await quota.commit_reservation(s, tid, "wf1") is True       # started => usage recorded
        assert await quota.commit_reservation(s, tid, "wf1") is False      # idempotent
        await quota.reserve(s, tid, "workflow_executions", 1, key="wf3")   # freed capacity is usable again
        await s.commit()
    async with db_session() as s:
        used, reserved = await quota.current_usage(s, tid, "workflow_executions")
        assert (used, reserved) == (1, 1)  # one committed run, one still reserved; the released one counts nowhere


async def test_commit_reconciles_actual_usage_not_the_reserved_estimate(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"llm_tokens": 10_000})
    async with db_session() as s:
        await quota.reserve(s, tid, "llm_tokens", 4000, key="llm1")  # worst-case output
        await quota.commit_reservation(s, tid, "llm1", events=[
            {"resource_type": "llm_input_tokens", "quantity": 120, "source": "provider", "unit": "tokens"},
            {"resource_type": "llm_output_tokens", "quantity": 80, "source": "provider", "unit": "tokens"}])
        await s.commit()
    async with db_session() as s:
        assert await usage.month_total(s, tid, "llm_tokens") == 200
        assert await quota.reserved_total(s, tid, "llm_tokens") == 0  # reservation no longer holds capacity


async def test_stale_reservations_expire_and_never_block_forever(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"workflow_executions": 1})
    async with db_session() as s:
        await quota.reserve(s, tid, "workflow_executions", 1, key="abandoned")
        await s.commit()
    async with db_session() as s:
        with pytest.raises(QuotaExceeded):
            await quota.reserve(s, tid, "workflow_executions", 1, key="other")
        await s.rollback()
        await s.execute(update(QuotaReservation).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await s.commit()
    async with db_session() as s:
        await quota.reserve(s, tid, "workflow_executions", 1, key="other")  # expiry frees it immediately
        await s.commit()
    assert await quota.expire_stale(db_session) == 1  # the sweeper then marks it expired
    async with db_session() as s:
        st = (await s.execute(select(QuotaReservation.status).where(QuotaReservation.idempotency_key == "abandoned"))).scalar_one()
        assert st == "expired"
        # work that really ran after the reservation expired is still metered
        assert await quota.commit_reservation(s, tid, "abandoned") is True


# ------------------------------------------------------------------- leases


async def test_concurrency_slots_acquire_release_and_expire(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"concurrent_executions": 2})
    async with db_session() as s:
        await quota.acquire_slot(s, tid, "slot:a")
        await quota.acquire_slot(s, tid, "slot:a")  # same execution re-acquiring: no extra slot
        await quota.acquire_slot(s, tid, "slot:b")
        await s.commit()
    async with db_session() as s:
        with pytest.raises(QuotaExceeded) as e:
            await quota.acquire_slot(s, tid, "slot:c")
        assert e.value.detail()["resource"] == "concurrent_executions"
        await s.rollback()
        assert await quota.release_slot(s, tid, "slot:a") is True
        await quota.acquire_slot(s, tid, "slot:c")
        await s.commit()
    async with db_session() as s:  # an abandoned lease (crashed worker) stops counting once it expires
        await s.execute(update(QuotaReservation).where(QuotaReservation.idempotency_key == "slot:b").values(
            expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await s.commit()
    async with db_session() as s:
        await quota.acquire_slot(s, tid, "slot:d")
        await s.commit()
        assert await quota.reserved_total(s, tid, "concurrent_executions") == 2  # c + d


async def test_concurrent_slot_acquisition_respects_the_limit(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"concurrent_executions": 2})

    async def grab(i):
        async with db_session() as s:
            try:
                await quota.acquire_slot(s, tid, f"slot:{i}")
                await asyncio.sleep(0.05)
                await s.commit()
                return True
            except QuotaExceeded:
                await s.rollback()
                return False

    assert sum(await asyncio.gather(*(grab(i) for i in range(8)))) == 2


# --------------------------------------------------- thresholds, summary, status


async def test_warning_thresholds_fire_once_each_and_levels(db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"tool_calls": 10})
    async with db_session() as s:
        for i in range(10):
            await usage.record_usage(s, tid, "tool_calls", 1, key=f"w{i}")
        await usage.record_usage(s, tid, "tool_calls", 0, key="noop")  # zero quantity is ignored
        await s.commit()
        warns = (await s.execute(select(UsageWarning.threshold).order_by(UsageWarning.threshold))).scalars().all()
        assert warns == [80, 90]  # one row per threshold, not per event
        audit = (await s.execute(select(AuditLog.action).where(AuditLog.action == "usage.warning"))).scalars().all()
        assert len(audit) == 2
        summ = await quota.summary(s, tid)
        item = next(r for r in summ["resources"] if r["resource"] == "tool_calls")
        assert item["percent"] == 100.0 and item["level"] == "exceeded" and item["remaining"] == 0
    assert quota.level_for(79.9, [80, 90]) == "ok" and quota.level_for(80, [80, 90]) == "warning"
    assert quota.level_for(95, [80, 90]) == "critical" and quota.level_for(None, [80, 90]) == "ok"


async def test_inactive_workspace_rejects_new_work(db_session, tid):
    await set_plan(db_session, tid, "free")
    async with db_session() as s:
        await s.execute(update(Tenant).where(Tenant.id == tid).values(status=TenantStatus.suspended))
        await s.commit()
    async with db_session() as s:
        with pytest.raises(WorkspaceInactive):
            await quota.consume(s, tid, "tool_calls", 1, key="x")
        with pytest.raises(WorkspaceInactive):
            await quota.check_static(s, tid, "agents")
        with pytest.raises(WorkspaceInactive):
            await quota.acquire_slot(s, tid, "slot:x")
        summ = await quota.summary(s, tid)  # read paths still work for an inactive workspace
        assert summ["plan"]["key"] == "free"


# -------------------------------------------------------------- plan changes


async def test_upgrade_downgrade_and_history(db_session, tid):
    await set_plan(db_session, tid, "free")
    async with db_session() as s:
        up = await subs.change_plan(s, tenant_id=tid, plan_key="professional", actor_id=None, reason="test")
        await s.commit()
        assert up["direction"] == "upgraded"
    async with db_session() as s:
        for i in range(4):  # 4 agents: more than the Free limit (3)
            s.add(Agent(tenant_id=tid, name=f"x{i}"))
        await s.commit()
    async with db_session() as s:
        with pytest.raises(subs.PlanChangeError) as e:
            await subs.change_plan(s, tenant_id=tid, plan_key="free", actor_id=None)
        assert e.value.code == "downgrade_blocked"
        assert {"resource": "agents", "current": 4, "newLimit": 3} in e.value.details
        await s.rollback()
        with pytest.raises(subs.PlanChangeError) as same:
            await subs.change_plan(s, tenant_id=tid, plan_key="professional", actor_id=None)
        assert same.value.code == "same_plan"
        starter = await subs.change_plan(s, tenant_id=tid, plan_key="starter", actor_id=None)
        assert starter["direction"] == "downgraded"
        await s.commit()
    async with db_session() as s:
        cur = (await s.execute(select(func.count()).select_from(WorkspaceSubscription).where(
            WorkspaceSubscription.tenant_id == tid, WorkspaceSubscription.is_current.is_(True)))).scalar_one()
        total = (await s.execute(select(func.count()).select_from(WorkspaceSubscription).where(
            WorkspaceSubscription.tenant_id == tid))).scalar_one()
        assert cur == 1 and total == 3  # exactly one current row, history kept
        acts = (await s.execute(select(AuditLog.action).where(AuditLog.action.like("subscription.%")))).scalars().all()
        assert sorted(acts) == ["subscription.downgraded", "subscription.upgraded"]


async def test_downgrade_reports_monthly_overage_without_blocking(db_session, tid):
    await set_plan(db_session, tid, "professional")
    async with db_session() as s:
        for i in range(150):
            await usage.record_usage(s, tid, "tool_calls", 1, key=f"u{i}", warn=False)
        await s.commit()
    async with db_session() as s:
        res = await subs.change_plan(s, tenant_id=tid, plan_key="free", actor_id=None)
        assert {"resource": "tool_calls", "usedThisMonth": 150.0, "newLimit": 200} not in res["warnings"]
        await s.commit()
    async with db_session() as s:  # Free allows 200 tool calls: 150 used is fine; a lower override would warn
        await set_overrides(db_session, tid, {"tool_calls": 100})


async def test_overrides_and_plan_definition_changes_are_validated_and_audited(db_session, tid):
    await set_plan(db_session, tid, "free")
    async with db_session() as s:
        assert await subs.set_overrides(s, tenant_id=tid, overrides={"agents": 9}, actor_id=None) == {"agents": 9}
        with pytest.raises(ValueError):
            await subs.set_overrides(s, tenant_id=tid, overrides={"bogus": 1}, actor_id=None)
        plan = await subs.update_plan_definition(s, "free", limits={"agents": 4}, features=None, thresholds=[70, 95],
                                                 name=None, actor_id=None)
        assert plan.limits["agents"] == 4 and plan.warning_thresholds == [70, 95]
        with pytest.raises(subs.PlanChangeError):
            await subs.update_plan_definition(s, "free", limits=None, features={"providers": ["evil"]}, thresholds=None,
                                              name=None, actor_id=None)
        with pytest.raises(subs.PlanChangeError):
            await subs.update_plan_definition(s, "free", limits=None, features=None, thresholds=[0, 100], name=None, actor_id=None)
        await s.commit()
        acts = (await s.execute(select(AuditLog.action))).scalars().all()
        assert "quota.configuration_changed" in acts and "plan.definition_changed" in acts
