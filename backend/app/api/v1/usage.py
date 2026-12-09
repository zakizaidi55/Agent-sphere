"""Usage dashboard APIs (read-only; counters can only be written by server code)."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import quota
from app.billing import usage as usage_lib
from app.billing.plans import ALL_LIMITS, USAGE_TYPES
from app.core.authorization import require_permission
from app.core.database import get_db
from app.core.tenant_context import TenantContext
from app.models.billing import QuotaReservation, UsageWarning

router = APIRouter(prefix="/usage", tags=["usage"])

_TYPES = sorted({t for ts in USAGE_TYPES.values() for t in ts} | set(ALL_LIMITS) |
                {"storage_bytes_delta"})


@router.get("/summary")
async def usage_summary(db: AsyncSession = Depends(get_db),
                        ctx: TenantContext = Depends(require_permission("usage:read"))) -> dict[str, Any]:
    """Plan, usage vs limits, remaining quota, warning levels and this month's source breakdown.
    Reachable even when quotas are exhausted (it only reads)."""
    summ = await quota.summary(db, ctx.tenant_id)
    start = usage_lib.month_start()
    rows = (await usage_lib.usage_series(db, ctx.tenant_id, period="month", start=start, end=start))
    by_source: dict[str, dict[str, float]] = {}
    cost = {"estimatedUsd": 0.0, "providerReportedUsd": 0.0}
    for r in rows:
        by_source.setdefault(r["resourceType"], {})[r["source"]] = r["quantity"]
        if r["costUsd"]:
            cost["estimatedUsd"] += r["costUsd"]  # cost_source is always 'estimated' today
    warnings = (await db.execute(select(UsageWarning).where(
        UsageWarning.tenant_id == ctx.tenant_id, UsageWarning.period_start == start
    ).order_by(UsageWarning.created_at.desc()))).scalars().all()
    return {**summ, "sources": by_source, "cost": {**cost, "pricingConfigured": usage_lib.llm_cost_usd(1, 1) is not None},
            "warnings": [{"resource": w.resource_type, "threshold": w.threshold, "at": w.created_at} for w in warnings]}


@router.get("/series")
async def usage_series(period: str = Query(default="day", pattern="^(day|month)$"), days: int = Query(default=30, ge=1, le=366),
                       resource: list[str] | None = Query(default=None), db: AsyncSession = Depends(get_db),
                       ctx: TenantContext = Depends(require_permission("usage:read"))) -> dict[str, Any]:
    if resource:
        bad = [r for r in resource if r not in _TYPES]
        if bad:
            raise HTTPException(status_code=422, detail=f"Unknown resource type(s): {bad}")
    end = datetime.now(UTC).date()
    start = end - timedelta(days=days - 1) if period == "day" else usage_lib.month_start(end - timedelta(days=days - 1))
    return {"period": period, "start": start.isoformat(), "end": end.isoformat(),
            "points": await usage_lib.usage_series(db, ctx.tenant_id, period=period, start=start, end=end,
                                                   resource_types=resource)}


@router.get("/events")
async def usage_events(resource_type: str | None = Query(default=None, alias="resourceType"),
                       limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
                       db: AsyncSession = Depends(get_db),
                       ctx: TenantContext = Depends(require_permission("usage:read"))) -> dict[str, Any]:
    if resource_type and resource_type not in _TYPES:
        raise HTTPException(status_code=422, detail="Unknown resource type")
    rows, total = await usage_lib.usage_history(db, ctx.tenant_id, resource_type=resource_type, limit=limit, offset=offset)
    return {"total": total, "items": [{
        "id": e.id, "resourceType": e.resource_type, "quantity": float(e.quantity), "unit": e.unit, "source": e.source,
        "occurredAt": e.occurred_at, "resourceId": e.resource_id, "executionId": e.execution_id,
        "metadata": e.event_metadata, "costUsd": float(e.cost_usd) if e.cost_usd is not None else None,
        "costSource": e.cost_source} for e in rows]}


@router.get("/reservations")
async def active_reservations(db: AsyncSession = Depends(get_db),
                              ctx: TenantContext = Depends(require_permission("usage:read"))) -> dict[str, Any]:
    rows = (await db.execute(select(QuotaReservation).where(
        QuotaReservation.tenant_id == ctx.tenant_id, QuotaReservation.status == "reserved",
        QuotaReservation.expires_at > func.now()).order_by(QuotaReservation.created_at.desc()).limit(100))).scalars().all()
    return {"items": [{"resource": r.resource_type, "kind": r.kind, "quantity": float(r.quantity),
                       "expiresAt": r.expires_at, "resourceId": r.resource_id} for r in rows]}
