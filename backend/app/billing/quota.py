"""Centralised, server-side quota enforcement.

Hard limits are enforced *before* the resource-consuming operation starts, inside
the caller's transaction, under a per-(workspace, resource) PostgreSQL advisory
lock (`pg_advisory_xact_lock`, released automatically at commit/rollback). Two
concurrent requests for the last unit of quota therefore serialise: the second
sees the first's row/reservation and is rejected — no bypass by racing.

Three mechanisms:
* **static** resources (members, agents, workflows, knowledge bases, documents,
  storage, integrations): live `COUNT/SUM` over the owning tables (the source of
  truth, so counters cannot drift) checked under the lock right before the insert;
* **monthly** resources (executions, tokens, tool calls, processed documents):
  `usage rollup + active reservations + requested <= limit`; long-running work uses
  reserve -> commit(actual)/release, simple work uses `consume` (check + record);
* **leases** (concurrent executions): a reservation row with a short TTL that the
  worker renews/releases; abandoned leases stop counting once expired and are
  swept by cron."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import usage
from app.billing.errors import FeatureNotAvailable, QuotaExceeded, WorkspaceInactive
from app.billing.plans import (
    ALL_LIMITS, LEASE_RESOURCES, MONTHLY_RESOURCES, STATIC_RESOURCES, USAGE_TYPES, EffectivePlan, resolve_plan,
)
from app.core.config import get_settings
from app.core.database import AdminSessionLocal, AsyncSessionLocal
from app.models.billing import QuotaReservation
from app.models.identity import Invitation, InvitationStatus, Membership, MembershipStatus, Tenant, TenantStatus


async def lock(db: AsyncSession, tenant_id: uuid.UUID, resource: str) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                     {"k": f"quota:{tenant_id}:{resource}"})


async def ensure_active(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    status = (await db.execute(select(Tenant.status).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if status is not None and status != TenantStatus.active:
        raise WorkspaceInactive(status.value)


async def static_usage(db: AsyncSession, tenant_id: uuid.UUID, resource: str) -> int:
    from app.models.agent import Agent
    from app.models.integration import IntegrationConnection
    from app.models.knowledge import KbDocument, KnowledgeBase
    from app.models.workflow import Workflow

    def count(model, *conds):
        return select(func.count()).select_from(model).where(*conds)

    if resource == "members":
        active = (await db.execute(count(Membership, Membership.tenant_id == tenant_id,
                                         Membership.status == MembershipStatus.active))).scalar_one()
        pending = (await db.execute(count(Invitation, Invitation.tenant_id == tenant_id,
                                          Invitation.status == InvitationStatus.pending,
                                          Invitation.expires_at > datetime.now(UTC)))).scalar_one()
        return int(active) + int(pending)
    if resource == "agents":
        return int((await db.execute(count(Agent, Agent.tenant_id == tenant_id))).scalar_one())
    if resource == "workflows":
        return int((await db.execute(count(Workflow, Workflow.tenant_id == tenant_id))).scalar_one())
    if resource == "knowledge_bases":
        return int((await db.execute(count(KnowledgeBase, KnowledgeBase.tenant_id == tenant_id))).scalar_one())
    if resource == "documents":
        return int((await db.execute(count(KbDocument, KbDocument.tenant_id == tenant_id))).scalar_one())
    if resource == "storage_bytes":
        return int((await db.execute(select(func.coalesce(func.sum(KbDocument.size_bytes), 0)).where(
            KbDocument.tenant_id == tenant_id))).scalar_one())
    if resource == "integrations":
        return int((await db.execute(count(IntegrationConnection, IntegrationConnection.tenant_id == tenant_id,
                                           IntegrationConnection.status != "revoked"))).scalar_one())
    raise ValueError(f"not a static resource: {resource}")


async def reserved_total(db: AsyncSession, tenant_id: uuid.UUID, resource: str) -> Decimal:
    return Decimal((await db.execute(select(func.coalesce(func.sum(QuotaReservation.quantity), 0)).where(
        QuotaReservation.tenant_id == tenant_id, QuotaReservation.resource_type == resource,
        QuotaReservation.status == "reserved", QuotaReservation.expires_at > func.now()))).scalar_one())


async def current_usage(db: AsyncSession, tenant_id: uuid.UUID, resource: str) -> tuple[Decimal, Decimal]:
    """(used, reserved) for any limited resource."""
    if resource in STATIC_RESOURCES:
        return Decimal(await static_usage(db, tenant_id, resource)), Decimal(0)
    if resource in LEASE_RESOURCES:
        return Decimal(0), await reserved_total(db, tenant_id, resource)
    return await usage.month_total(db, tenant_id, resource), await reserved_total(db, tenant_id, resource)


async def _enforce(db: AsyncSession, tenant_id: uuid.UUID, resource: str, requested: float) -> EffectivePlan:
    plan = await resolve_plan(db, tenant_id)
    limit = plan.limit(resource)
    if limit is None:
        return plan
    used, reserved = await current_usage(db, tenant_id, resource)
    if used + reserved + Decimal(str(requested)) > limit:
        await _audit_violation(db, tenant_id, resource, float(used), limit, requested)
        raise QuotaExceeded(resource, current=float(used + reserved), limit=limit, requested=requested,
                            reserved=float(reserved))
    return plan


async def _audit_violation(db, tenant_id, resource, used, limit, requested) -> None:
    from app.core.audit import record_audit_event

    # Written on the caller's transaction; the caller is about to roll back on QuotaExceeded, so persist
    # the violation through a separate short transaction (best effort, never masks the quota error).
    try:
        async with AsyncSessionLocal() as s:
            await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant_id)})
            await record_audit_event(s, action="quota.violation", resource_type="quota", resource_id=resource,
                                     tenant_id=tenant_id,
                                     metadata={"used": used, "limit": limit, "requested": requested})
            await s.commit()
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ static


async def check_static(db: AsyncSession, tenant_id: uuid.UUID, resource: str, requested: int = 1) -> None:
    """Call immediately before inserting the new row, in the same transaction."""
    await ensure_active(db, tenant_id)
    await lock(db, tenant_id, resource)
    await _enforce(db, tenant_id, resource, requested)


async def ensure_provider_allowed(db: AsyncSession, tenant_id: uuid.UUID, provider: str) -> None:
    plan = await resolve_plan(db, tenant_id)
    if not plan.provider_allowed(provider):
        raise FeatureNotAvailable(f"{provider} integration", plan.plan_name)


# ----------------------------------------------------------------- monthly


async def check_remaining(db: AsyncSession, tenant_id: uuid.UUID, resource: str, minimum: float = 1) -> None:
    """Non-consuming guard: fails when less than `minimum` is left this month."""
    await ensure_active(db, tenant_id)
    await _enforce(db, tenant_id, resource, minimum)


async def consume(
    db: AsyncSession, tenant_id: uuid.UUID, resource: str, quantity: float, *, key: str, **usage_kwargs: Any,
) -> bool:
    """check + record atomically. Idempotent: a key that was already recorded is not charged twice."""
    from app.models.billing import UsageEvent

    already = (await db.execute(select(UsageEvent.id).where(
        UsageEvent.tenant_id == tenant_id, UsageEvent.idempotency_key == key))).first()
    if already:
        return False
    await ensure_active(db, tenant_id)
    await lock(db, tenant_id, resource)
    again = (await db.execute(select(UsageEvent.id).where(
        UsageEvent.tenant_id == tenant_id, UsageEvent.idempotency_key == key))).first()
    if again:
        return False
    await _enforce(db, tenant_id, resource, quantity)
    return await usage.record_usage(db, tenant_id, resource, quantity, key=key, **usage_kwargs)


async def reserve(
    db: AsyncSession, tenant_id: uuid.UUID, resource: str, quantity: float, *, key: str, kind: str = "monthly",
    ttl_seconds: int | None = None, resource_id: str | None = None,
) -> QuotaReservation:
    """Idempotent: re-reserving an existing key returns the existing reservation unchanged."""
    existing = (await db.execute(select(QuotaReservation).where(
        QuotaReservation.tenant_id == tenant_id, QuotaReservation.idempotency_key == key))).scalar_one_or_none()
    if existing is not None:
        return existing
    await ensure_active(db, tenant_id)
    await lock(db, tenant_id, resource)
    existing = (await db.execute(select(QuotaReservation).where(
        QuotaReservation.tenant_id == tenant_id, QuotaReservation.idempotency_key == key))).scalar_one_or_none()
    if existing is not None:
        return existing
    await _enforce(db, tenant_id, resource, quantity)
    s = get_settings()
    ttl = ttl_seconds or (s.quota_lease_ttl_seconds if kind == "lease" else s.quota_reservation_ttl_seconds)
    res = QuotaReservation(tenant_id=tenant_id, resource_type=resource, quantity=Decimal(str(quantity)), kind=kind,
                           status="reserved", idempotency_key=key, resource_id=resource_id,
                           expires_at=datetime.now(UTC) + timedelta(seconds=ttl))
    db.add(res)
    await db.flush()
    return res


async def commit_reservation(
    db: AsyncSession, tenant_id: uuid.UUID, key: str, *, events: list[dict[str, Any]] | None = None,
) -> bool:
    """Reconcile: mark committed and record the *actual* usage (default: the reserved quantity).
    `events` = [{"resource_type", "quantity", "source", "unit", "cost_usd", "metadata", ...}].
    Idempotent: a second commit is a no-op. Work that really happened is metered even when the
    reservation already expired (the usage is real); it simply may exceed the limit slightly."""
    res = (await db.execute(select(QuotaReservation).where(
        QuotaReservation.tenant_id == tenant_id, QuotaReservation.idempotency_key == key).with_for_update())
    ).scalar_one_or_none()
    if res is None or res.status == "committed":
        return False
    res.status = "committed"
    for i, ev in enumerate(events or [{"resource_type": res.resource_type, "quantity": res.quantity}]):
        ev = dict(ev)
        await usage.record_usage(db, tenant_id, ev.pop("resource_type"), ev.pop("quantity"),
                                 key=f"commit:{key}:{i}", resource_id=ev.pop("resource_id", res.resource_id), **ev)
    await db.flush()
    return True


async def release_reservation(db: AsyncSession, tenant_id: uuid.UUID, key: str) -> bool:
    """Releases an uncommitted reservation (operation failed/cancelled before consuming anything)."""
    r = await db.execute(update(QuotaReservation).where(
        QuotaReservation.tenant_id == tenant_id, QuotaReservation.idempotency_key == key,
        QuotaReservation.status == "reserved").values(status="released"))
    return bool(r.rowcount)


# ------------------------------------------------------------------ leases


async def acquire_slot(db: AsyncSession, tenant_id: uuid.UUID, key: str, *, ttl_seconds: int | None = None) -> QuotaReservation:
    """Concurrency slot for one running execution. Re-acquiring a still-valid key is a no-op;
    a released/expired key is re-acquired (a retried job gets a fresh lease)."""
    existing = (await db.execute(select(QuotaReservation).where(
        QuotaReservation.tenant_id == tenant_id, QuotaReservation.idempotency_key == key
    ).with_for_update())).scalar_one_or_none()
    if existing is not None and existing.status == "reserved" and existing.expires_at > datetime.now(UTC):
        return existing
    await ensure_active(db, tenant_id)
    await lock(db, tenant_id, "concurrent_executions")
    plan = await resolve_plan(db, tenant_id)
    limit = plan.limit("concurrent_executions")
    held = await reserved_total(db, tenant_id, "concurrent_executions")
    if existing is not None and existing.status == "reserved":  # expired but not swept: our own stale lease
        held -= existing.quantity if existing.expires_at > datetime.now(UTC) else 0
    if limit is not None and held + 1 > limit:
        raise QuotaExceeded("concurrent_executions", current=float(held), limit=limit, requested=1)
    ttl = ttl_seconds or get_settings().quota_lease_ttl_seconds
    if existing is not None:
        existing.status = "reserved"
        existing.expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
        await db.flush()
        return existing
    res = QuotaReservation(tenant_id=tenant_id, resource_type="concurrent_executions", quantity=Decimal(1),
                           kind="lease", status="reserved", idempotency_key=key,
                           expires_at=datetime.now(UTC) + timedelta(seconds=ttl))
    db.add(res)
    await db.flush()
    return res


async def renew_slot(db: AsyncSession, tenant_id: uuid.UUID, key: str, *, ttl_seconds: int | None = None) -> bool:
    ttl = ttl_seconds or get_settings().quota_lease_ttl_seconds
    r = await db.execute(update(QuotaReservation).where(
        QuotaReservation.tenant_id == tenant_id, QuotaReservation.idempotency_key == key,
        QuotaReservation.status == "reserved").values(expires_at=datetime.now(UTC) + timedelta(seconds=ttl)))
    return bool(r.rowcount)


async def release_slot(db: AsyncSession, tenant_id: uuid.UUID, key: str) -> bool:
    return await release_reservation(db, tenant_id, key)


async def expire_stale(session_factory=None) -> int:
    """Cron: flip abandoned reservations/leases to `expired` (they already stopped counting at expiry)."""
    async with (session_factory or AdminSessionLocal)() as s:
        r = await s.execute(update(QuotaReservation).where(
            QuotaReservation.status == "reserved", QuotaReservation.expires_at < func.now()).values(status="expired"))
        await s.commit()
        return r.rowcount or 0


# ------------------------------------------------------------------ summary


def level_for(percent: float | None, thresholds: list[int]) -> str:
    if percent is None:
        return "ok"
    if percent >= 100:
        return "exceeded"
    ts = sorted(thresholds)
    if ts and percent >= ts[-1]:
        return "critical"
    if ts and percent >= ts[0]:
        return "warning"
    return "ok"


async def summary(db: AsyncSession, tenant_id: uuid.UUID) -> dict[str, Any]:
    plan = await resolve_plan(db, tenant_id)
    items = []
    for resource in ALL_LIMITS:
        used, reserved = await current_usage(db, tenant_id, resource)
        limit = plan.limit(resource)
        total = used + reserved
        percent = None if not limit and limit != 0 else (100.0 if limit == 0 else float(total) / limit * 100)
        items.append({
            "resource": resource,
            "kind": "static" if resource in STATIC_RESOURCES else "lease" if resource in LEASE_RESOURCES else "monthly",
            "used": float(used), "reserved": float(reserved), "limit": limit,
            "remaining": None if limit is None else max(float(limit) - float(total), 0),
            "percent": None if percent is None else round(percent, 1),
            "level": level_for(percent, plan.thresholds),
        })
    return {"plan": {"key": plan.plan_key, "name": plan.plan_name, "status": plan.status,
                     "features": plan.features, "thresholds": plan.thresholds, "overrides": plan.overrides},
            "periodStart": usage.month_start().isoformat(), "periodEnd": usage.next_month_start(usage.month_start()).isoformat(),
            "resources": items}
