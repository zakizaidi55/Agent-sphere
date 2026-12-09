from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, update

from app.billing import plans as plan_lib
from app.models.billing import Plan, WorkspaceSubscription
from app.models.identity import Tenant

BASE = "/api/v1"


async def tenant_a_id(db_session) -> uuid.UUID:
    async with db_session() as s:
        return (await s.execute(select(Tenant.id).where(Tenant.slug == "tenant-a"))).scalar_one()


async def set_plan(db_session, tenant_id: uuid.UUID, key: str, overrides: dict[str, Any] | None = None) -> None:
    """Directly (admin session) put a workspace on a plan, optionally with limit overrides."""
    async with db_session() as s:
        plan = (await s.execute(select(Plan).where(Plan.key == key))).scalar_one()
        await s.execute(update(WorkspaceSubscription).where(
            WorkspaceSubscription.tenant_id == tenant_id).values(is_current=False))
        s.add(WorkspaceSubscription(tenant_id=tenant_id, plan_id=plan.id, status="active", is_current=True,
                                    limit_overrides=overrides or {}))
        await s.commit()


async def set_overrides(db_session, tenant_id: uuid.UUID, overrides: dict[str, Any]) -> None:
    async with db_session() as s:
        sub = await plan_lib.get_current_subscription(s, tenant_id)
        if sub is None:
            plan = (await s.execute(select(Plan).where(Plan.key == "enterprise"))).scalar_one()
            s.add(WorkspaceSubscription(tenant_id=tenant_id, plan_id=plan.id, is_current=True, limit_overrides=overrides))
        else:
            sub.limit_overrides = {**(sub.limit_overrides or {}), **overrides}
        await s.commit()


async def events(db_session, tenant_id, resource_type: str | None = None):
    from app.models.billing import UsageEvent

    async with db_session() as s:
        q = select(UsageEvent).where(UsageEvent.tenant_id == tenant_id)
        if resource_type:
            q = q.where(UsageEvent.resource_type == resource_type)
        return list((await s.execute(q.order_by(UsageEvent.occurred_at))).scalars())
