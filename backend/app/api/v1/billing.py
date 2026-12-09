"""Plans and subscriptions (no payment processing exists — see docs) plus platform-admin controls."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import plans as plan_lib
from app.billing import quota
from app.billing import subscriptions as subs
from app.core.authorization import require_permission
from app.core.config import get_settings
from app.core.database import AdminSessionLocal, get_db
from app.core.tenant_context import TenantContext
from app.models.billing import Plan, WorkspaceSubscription
from app.models.identity import Tenant

router = APIRouter(tags=["billing"])


class PlanChange(BaseModel):
    planKey: str = Field(min_length=1, max_length=32)
    reason: str | None = Field(default=None, max_length=255)


class PlanDefinition(BaseModel):
    name: str | None = None
    limits: dict[str, int | None] | None = None
    features: dict[str, Any] | None = None
    warningThresholds: list[int] | None = None


class Overrides(BaseModel):
    limits: dict[str, int | None]


def _plan(p: Plan) -> dict[str, Any]:
    return {"key": p.key, "name": p.name, "description": p.description, "limits": p.limits, "features": p.features,
            "warningThresholds": p.warning_thresholds, "sortOrder": p.sort_order}


def _err(e: subs.PlanChangeError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message, "details": e.details})


async def _commit(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    await db.commit()
    await db.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant_id)})


@router.get("/plans")
async def list_plans(db: AsyncSession = Depends(get_db), ctx: TenantContext = Depends(require_permission("workspace:read"))):
    plans = (await db.execute(select(Plan).where(Plan.is_public.is_(True)).order_by(Plan.sort_order))).scalars().all()
    current = await plan_lib.resolve_plan(db, ctx.tenant_id)
    s = get_settings()
    return {"plans": [_plan(p) for p in plans], "currentPlanKey": current.plan_key,
            "limitKeys": plan_lib.ALL_LIMITS,
            "billing": {"paymentProviderConfigured": False, "selfServicePlanChange": s.plan_self_service,
                        "message": "Payment processing is not enabled. Plan changes are applied directly without "
                                   "any charge, and no invoices exist."}}


@router.get("/subscription")
async def get_subscription(db: AsyncSession = Depends(get_db),
                           ctx: TenantContext = Depends(require_permission("workspace:read"))):
    eff = await plan_lib.resolve_plan(db, ctx.tenant_id)
    hist = (await db.execute(select(WorkspaceSubscription, Plan.key).join(Plan, Plan.id == WorkspaceSubscription.plan_id)
                             .where(WorkspaceSubscription.tenant_id == ctx.tenant_id)
                             .order_by(WorkspaceSubscription.created_at.desc()).limit(20))).all()
    return {"current": {"planKey": eff.plan_key, "planName": eff.plan_name, "status": eff.status,
                        "effectiveAt": eff.effective_at, "limitOverrides": eff.overrides,
                        "limits": eff.limits, "features": eff.features, "warningThresholds": eff.thresholds},
            "history": [{"id": s.id, "planKey": k, "status": s.status, "isCurrent": s.is_current,
                         "effectiveAt": s.effective_at, "endsAt": s.ends_at, "reason": s.change_reason} for s, k in hist]}


@router.put("/subscription")
async def change_subscription(payload: PlanChange, db: AsyncSession = Depends(get_db),
                              ctx: TenantContext = Depends(require_permission("billing:manage"))):
    """Internal plan change. Allowed for owners only while `PLAN_SELF_SERVICE` is enabled (the default
    until a billing provider exists); otherwise platform administrators assign plans."""
    if not get_settings().plan_self_service:
        raise HTTPException(status_code=403, detail={
            "code": "plan_change_not_self_service",
            "message": "Plan changes are managed by platform administrators for this deployment."})
    try:
        result = await subs.change_plan(db, tenant_id=ctx.tenant_id, plan_key=payload.planKey, actor_id=ctx.user_id,
                                        reason=payload.reason)
    except subs.PlanChangeError as e:
        await db.rollback()
        raise _err(e) from e
    await _commit(db, ctx.tenant_id)
    return result


# ------------------------------------------------------------ platform admin


def _admin_session():
    return AdminSessionLocal()


@router.put("/admin/plans/{key}")
async def admin_update_plan(key: str, payload: PlanDefinition,
                            ctx: TenantContext = Depends(require_permission("platform:manage_plans"))):
    async with _admin_session() as s:
        try:
            plan = await subs.update_plan_definition(s, key, limits=payload.limits, features=payload.features,
                                                     thresholds=payload.warningThresholds, name=payload.name,
                                                     actor_id=ctx.user_id)
        except (subs.PlanChangeError, ValueError) as e:
            await s.rollback()
            if isinstance(e, ValueError):
                raise HTTPException(status_code=422, detail=str(e)) from e
            raise _err(e) from e
        await s.commit()
        await s.refresh(plan)
        return _plan(plan)


@router.put("/admin/workspaces/{tenant_id}/subscription")
async def admin_assign_plan(tenant_id: uuid.UUID, payload: PlanChange,
                            ctx: TenantContext = Depends(require_permission("platform:manage_plans"))):
    async with _admin_session() as s:
        if (await s.execute(select(Tenant.id).where(Tenant.id == tenant_id))).scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Workspace not found")
        try:
            result = await subs.change_plan(s, tenant_id=tenant_id, plan_key=payload.planKey, actor_id=ctx.user_id,
                                            reason=payload.reason or "assigned by platform administrator")
        except subs.PlanChangeError as e:
            await s.rollback()
            raise _err(e) from e
        await s.commit()
        return result


@router.put("/admin/workspaces/{tenant_id}/limit-overrides")
async def admin_set_overrides(tenant_id: uuid.UUID, payload: Overrides,
                              ctx: TenantContext = Depends(require_permission("platform:manage_plans"))):
    async with _admin_session() as s:
        try:
            clean = await subs.set_overrides(s, tenant_id=tenant_id, overrides=payload.limits, actor_id=ctx.user_id)
        except subs.PlanChangeError as e:
            await s.rollback()
            raise _err(e) from e
        except ValueError as e:
            await s.rollback()
            raise HTTPException(status_code=422, detail=str(e)) from e
        await s.commit()
        return {"limitOverrides": clean}


@router.get("/admin/workspaces/{tenant_id}/usage")
async def admin_workspace_usage(tenant_id: uuid.UUID,
                                ctx: TenantContext = Depends(require_permission("platform:manage_plans"))):
    async with _admin_session() as s:
        return await quota.summary(s, tenant_id)
