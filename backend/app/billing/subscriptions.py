"""Subscription assignment and safe plan changes. No payment processing exists:
a plan change is an internal administrative action (owner self-service while
`PLAN_SELF_SERVICE` is on, or a platform administrator). Provider columns on the
subscription row are reserved for a future billing integration."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import plans as plan_lib
from app.billing import quota
from app.billing.plans import STATIC_RESOURCES, validate_limits
from app.core.audit import record_audit_event
from app.core.config import get_settings
from app.models.billing import Plan, WorkspaceSubscription


class PlanChangeError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409, details: Any = None) -> None:
        super().__init__(message)
        self.code, self.message, self.status_code, self.details = code, message, status_code, details


async def assign_default_subscription(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID | None) -> None:
    plan = await plan_lib.get_plan_by_key(db, get_settings().default_plan_key)
    if plan is None:
        return  # plans not seeded: resolve_plan falls back to the legacy default
    db.add(WorkspaceSubscription(tenant_id=tenant_id, plan_id=plan.id, status="active", is_current=True,
                                 changed_by=user_id, change_reason="workspace created"))
    await db.flush()


async def downgrade_blockers(db: AsyncSession, tenant_id: uuid.UUID, new_limits: dict[str, int | None]) -> list[dict[str, Any]]:
    """Static resources already above the target plan's limit. Nothing is deleted automatically:
    the change is refused until the workspace is back within the limits."""
    blockers = []
    for resource in STATIC_RESOURCES:
        limit = new_limits.get(resource)
        if limit is None:
            continue
        used = await quota.static_usage(db, tenant_id, resource)
        if used > limit:
            blockers.append({"resource": resource, "current": used, "newLimit": limit})
    return blockers


async def change_plan(
    db: AsyncSession, *, tenant_id: uuid.UUID, plan_key: str, actor_id: uuid.UUID | None, reason: str | None = None,
    keep_overrides: bool = False,
) -> dict[str, Any]:
    new_plan = await plan_lib.get_plan_by_key(db, plan_key)
    if new_plan is None:
        raise PlanChangeError("unknown_plan", f"Plan '{plan_key}' does not exist", 404)
    current = await plan_lib.resolve_plan(db, tenant_id)
    if current.plan_key == plan_key and current.status in {"active", "trialing"}:
        raise PlanChangeError("same_plan", "The workspace is already on this plan", 409)
    await quota.lock(db, tenant_id, "plan_change")
    new_limits = {**{k: None for k in plan_lib.ALL_LIMITS}, **(new_plan.limits or {})}
    blockers = await downgrade_blockers(db, tenant_id, new_limits)
    if blockers:
        raise PlanChangeError(
            "downgrade_blocked",
            "The workspace currently uses more than the target plan allows. Reduce usage first.", 409, blockers)
    # monthly counters never block a change; they are reported so the UI can explain
    warnings = []
    for resource in plan_lib.MONTHLY_RESOURCES:
        limit = new_limits.get(resource)
        used, _ = await quota.current_usage(db, tenant_id, resource)
        if limit is not None and used > limit:
            warnings.append({"resource": resource, "usedThisMonth": float(used), "newLimit": limit})
    old = await plan_lib.get_current_subscription(db, tenant_id)
    overrides = dict(old.limit_overrides) if (old and keep_overrides) else {}
    if old is not None:
        await db.execute(update(WorkspaceSubscription).where(WorkspaceSubscription.id == old.id).values(
            is_current=False, ends_at=datetime.now(UTC)))
    sub = WorkspaceSubscription(tenant_id=tenant_id, plan_id=new_plan.id, status="active", is_current=True,
                                limit_overrides=overrides, changed_by=actor_id,
                                change_reason=(reason or "plan change")[:255])
    db.add(sub)
    await db.flush()
    direction = _direction(current.plan_key, new_plan.key)
    await record_audit_event(db, action=f"subscription.{direction}", resource_type="subscription",
                             resource_id=str(sub.id), tenant_id=tenant_id, user_id=actor_id,
                             metadata={"from": current.plan_key, "to": new_plan.key, "reason": reason})
    return {"from": current.plan_key, "to": new_plan.key, "direction": direction, "warnings": warnings,
            "subscriptionId": str(sub.id)}


def _direction(old: str, new: str) -> str:
    order = {p["key"]: p["sort_order"] for p in plan_lib.DEFAULT_PLANS}
    a, b = order.get(old, 0), order.get(new, 0)
    return "upgraded" if b > a else "downgraded" if b < a else "changed"


async def set_overrides(db: AsyncSession, *, tenant_id: uuid.UUID, overrides: dict[str, Any], actor_id: uuid.UUID | None) -> dict:
    clean = validate_limits(overrides)
    sub = await plan_lib.get_current_subscription(db, tenant_id)
    if sub is None:
        raise PlanChangeError("no_subscription", "The workspace has no subscription", 404)
    before = dict(sub.limit_overrides or {})
    sub.limit_overrides = clean
    await db.flush()
    await record_audit_event(db, action="quota.configuration_changed", resource_type="subscription",
                             resource_id=str(sub.id), tenant_id=tenant_id, user_id=actor_id,
                             metadata={"before": before, "after": clean})
    return clean


async def update_plan_definition(db: AsyncSession, key: str, *, limits: dict | None, features: dict | None,
                                 thresholds: list[int] | None, name: str | None, actor_id: uuid.UUID | None) -> Plan:
    plan = await plan_lib.get_plan_by_key(db, key)
    if plan is None:
        raise PlanChangeError("unknown_plan", f"Plan '{key}' does not exist", 404)
    before = {"limits": plan.limits, "features": plan.features, "thresholds": plan.warning_thresholds}
    if limits is not None:
        plan.limits = {**(plan.limits or {}), **validate_limits(limits)}
    if features is not None:
        providers = features.get("providers")
        if providers is not None and not set(providers) <= set(plan_lib.ALL_PROVIDERS):
            raise PlanChangeError("invalid_features", "Unknown provider in features.providers", 422)
        plan.features = {**(plan.features or {}), **features}
    if thresholds is not None:
        if not thresholds or any((not isinstance(t, int)) or not 1 <= t <= 99 for t in thresholds):
            raise PlanChangeError("invalid_thresholds", "Thresholds must be integers between 1 and 99", 422)
        plan.warning_thresholds = sorted(set(thresholds))
    if name:
        plan.name = name[:64]
    await db.flush()
    await record_audit_event(db, action="plan.definition_changed", resource_type="plan", resource_id=key,
                             user_id=actor_id, metadata={"before": before, "after": {
                                 "limits": plan.limits, "features": plan.features, "thresholds": plan.warning_thresholds}})
    return plan
