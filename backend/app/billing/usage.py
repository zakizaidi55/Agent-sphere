"""Central usage metering. Every module records usage through `record_usage`;
nothing else keeps counters.

Metering rules (see docs/workspace-usage.md):
* one logical operation = one idempotency key => retries / duplicate worker
  messages insert nothing the second time (UNIQUE (tenant_id, key));
* rollups (day + month) are updated in the *same transaction* and only when the
  event row was actually inserted, so ledger and counters cannot diverge;
* `source` is `provider` (reported by the provider), `estimated` (chars/4, only
  when the provider reports nothing) or `measured` (counted by AgentSphere);
* cost is recorded only when pricing is configured and is always labelled `estimated`."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import MONTHLY_RESOURCES, USAGE_TYPES
from app.core.audit import record_audit_event
from app.core.config import get_settings
from app.models.billing import UsageEvent, UsageRollup, UsageWarning

SOURCES = ("provider", "estimated", "measured")


def month_start(dt: datetime | date | None = None) -> date:
    d = dt.astimezone(UTC).date() if isinstance(dt, datetime) else (dt or datetime.now(UTC).date())
    return d.replace(day=1)


def next_month_start(d: date) -> date:
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def estimate_tokens(*texts: str) -> int:
    """Rough chars/4 estimate. Only used when a provider reports no usage, and always labelled `estimated`."""
    return max(1, math.ceil(sum(len(t or "") for t in texts) / 4))


def llm_cost_usd(input_tokens: int, output_tokens: int) -> Decimal | None:
    s = get_settings()
    if s.openai_input_cost_per_1k_tokens is None or s.openai_output_cost_per_1k_tokens is None:
        return None  # no pricing configured => never invent a cost
    return (Decimal(input_tokens) / 1000 * s.openai_input_cost_per_1k_tokens
            + Decimal(output_tokens) / 1000 * s.openai_output_cost_per_1k_tokens)


def embedding_cost_usd(tokens: int) -> Decimal | None:
    price = get_settings().embedding_cost_per_1k_tokens
    return None if price is None else Decimal(tokens) / 1000 * price


def quota_resource_for(event_type: str) -> str:
    for res, types in USAGE_TYPES.items():
        if event_type in types:
            return res
    return event_type


async def record_usage(
    db: AsyncSession, tenant_id: uuid.UUID, resource_type: str, quantity: int | float | Decimal, *,
    key: str, source: str = "measured", unit: str = "count", occurred_at: datetime | None = None,
    resource_id: str | None = None, execution_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None, cost_usd: Decimal | None = None, warn: bool = True,
) -> bool:
    """Returns True if a new event was recorded, False if `key` was already recorded."""
    if source not in SOURCES:
        raise ValueError(f"invalid usage source {source!r}")
    qty = Decimal(str(quantity))
    if qty == 0:
        return False
    when = occurred_at or datetime.now(UTC)
    stmt = (
        pg_insert(UsageEvent).values(
            tenant_id=tenant_id, resource_type=resource_type, quantity=qty, unit=unit, source=source,
            idempotency_key=key, occurred_at=when, resource_id=resource_id, execution_id=execution_id,
            user_id=user_id, event_metadata=_safe_meta(metadata or {}), cost_usd=cost_usd,
            cost_source="estimated" if cost_usd is not None else None,
        ).on_conflict_do_nothing(constraint="uq_usage_event_key").returning(UsageEvent.id)
    )
    inserted = (await db.execute(stmt)).scalar_one_or_none()
    if inserted is None:
        return False
    for period, start in (("day", when.astimezone(UTC).date()), ("month", month_start(when))):
        up = pg_insert(UsageRollup).values(
            tenant_id=tenant_id, period=period, period_start=start, resource_type=resource_type, source=source,
            quantity=qty, event_count=1, cost_usd=cost_usd or Decimal(0))
        await db.execute(up.on_conflict_do_update(
            index_elements=["tenant_id", "period", "period_start", "resource_type", "source"],
            set_={"quantity": UsageRollup.quantity + up.excluded.quantity,
                  "event_count": UsageRollup.event_count + 1,
                  "cost_usd": UsageRollup.cost_usd + up.excluded.cost_usd}))
    if warn:
        await _maybe_warn(db, tenant_id, quota_resource_for(resource_type), when)
    return True


_SENSITIVE = ("prompt", "content", "text", "body", "secret", "password", "authorization", "api_key", "credential")


def _safe_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Usage metadata is for attribution only: drop anything that looks like content/secrets
    (token *counts* use the keys input/output/total, not 'token')."""
    out: dict[str, Any] = {}
    for k, v in meta.items():
        if any(s in k.lower() for s in _SENSITIVE):
            continue
        out[k] = v if isinstance(v, (int, float, bool, type(None))) else str(v)[:200]
    return out


async def month_total(db: AsyncSession, tenant_id: uuid.UUID, resource: str, start: date | None = None) -> Decimal:
    types = USAGE_TYPES.get(resource, [resource])
    total = (await db.execute(
        select(func.coalesce(func.sum(UsageRollup.quantity), 0)).where(
            UsageRollup.tenant_id == tenant_id, UsageRollup.period == "month",
            UsageRollup.period_start == (start or month_start()), UsageRollup.resource_type.in_(types))
    )).scalar_one()
    return Decimal(total)


async def _maybe_warn(db: AsyncSession, tenant_id: uuid.UUID, resource: str, when: datetime) -> None:
    if resource not in MONTHLY_RESOURCES:
        return
    from app.billing.plans import resolve_plan

    plan = await resolve_plan(db, tenant_id)
    limit = plan.limit(resource)
    if not limit:
        return
    pct = float(await month_total(db, tenant_id, resource, month_start(when))) / limit * 100
    for threshold in sorted(plan.thresholds):
        if pct < threshold:
            continue
        ins = (await db.execute(pg_insert(UsageWarning).values(
            tenant_id=tenant_id, resource_type=resource, period_start=month_start(when), threshold=threshold
        ).on_conflict_do_nothing(constraint="uq_usage_warning").returning(UsageWarning.id))).scalar_one_or_none()
        if ins is not None:
            await record_audit_event(db, action="usage.warning", resource_type="usage", resource_id=resource,
                                     tenant_id=tenant_id, metadata={"threshold": threshold, "percent": round(pct, 1),
                                                                    "limit": limit})


# --------------------------------------------------------------- aggregation


async def usage_series(
    db: AsyncSession, tenant_id: uuid.UUID, *, period: str, start: date, end: date,
    resource_types: list[str] | None = None,
) -> list[dict[str, Any]]:
    q = select(UsageRollup).where(
        UsageRollup.tenant_id == tenant_id, UsageRollup.period == period,
        UsageRollup.period_start >= start, UsageRollup.period_start <= end)
    if resource_types:
        q = q.where(UsageRollup.resource_type.in_(resource_types))
    rows = (await db.execute(q.order_by(UsageRollup.period_start, UsageRollup.resource_type))).scalars().all()
    return [{"periodStart": r.period_start.isoformat(), "resourceType": r.resource_type, "source": r.source,
             "quantity": float(r.quantity), "events": r.event_count,
             "costUsd": float(r.cost_usd) if r.cost_usd else None} for r in rows]


async def usage_history(
    db: AsyncSession, tenant_id: uuid.UUID, *, resource_type: str | None, limit: int, offset: int,
) -> tuple[list[UsageEvent], int]:
    conds = [UsageEvent.tenant_id == tenant_id]
    if resource_type:
        conds.append(UsageEvent.resource_type == resource_type)
    total = (await db.execute(select(func.count()).select_from(UsageEvent).where(*conds))).scalar_one()
    rows = (await db.execute(select(UsageEvent).where(*conds).order_by(UsageEvent.occurred_at.desc())
                             .limit(limit).offset(offset))).scalars().all()
    return list(rows), int(total)
