"""Plan catalogue: default definitions, resource taxonomy, limit resolution.

Plan limits live in the `plans` table (editable by platform administrators);
`DEFAULT_PLANS` only seeds missing rows (never overwrites edits). A limit of
`None` means unlimited. There are no prices here on purpose: no billing
provider exists yet."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.billing import Plan, WorkspaceSubscription

GB = 1024 ** 3
MB = 1024 ** 2

# ---- resource taxonomy ------------------------------------------------------
STATIC_RESOURCES = ["members", "agents", "workflows", "knowledge_bases", "documents", "storage_bytes", "integrations"]
MONTHLY_RESOURCES = ["workflow_executions", "agent_executions", "llm_tokens", "embedding_tokens", "tool_calls",
                     "kb_documents_processed"]
LEASE_RESOURCES = ["concurrent_executions"]
ALL_LIMITS = STATIC_RESOURCES + MONTHLY_RESOURCES + LEASE_RESOURCES

# quota resource -> usage-event resource types that count toward it
USAGE_TYPES: dict[str, list[str]] = {
    "llm_tokens": ["llm_input_tokens", "llm_output_tokens"],
    "embedding_tokens": ["embedding_tokens"],
}
# usage-event types that are not quota-limited but are tracked
TRACKED_ONLY = ["storage_bytes_delta", "llm_cost", "embedding_query"]

ALL_PROVIDERS = ["http", "github", "slack", "smtp", "google_drive", "brave_search"]

DEFAULT_PLANS: list[dict[str, Any]] = [
    {
        "key": "free", "name": "Free", "sort_order": 10,
        "description": "For trying AgentSphere with a small team.",
        "limits": {"members": 3, "agents": 3, "workflows": 5, "knowledge_bases": 1, "documents": 25,
                   "storage_bytes": 50 * MB, "integrations": 2, "workflow_executions": 100, "agent_executions": 100,
                   "llm_tokens": 100_000, "embedding_tokens": 200_000, "tool_calls": 200,
                   "kb_documents_processed": 50, "concurrent_executions": 1},
        "features": {"providers": ["http", "brave_search"], "human_approval": True, "triggers": True},
    },
    {
        "key": "starter", "name": "Starter", "sort_order": 20,
        "description": "For small teams automating real work.",
        "limits": {"members": 10, "agents": 10, "workflows": 25, "knowledge_bases": 5, "documents": 250,
                   "storage_bytes": 1 * GB, "integrations": 5, "workflow_executions": 2_000, "agent_executions": 2_000,
                   "llm_tokens": 2_000_000, "embedding_tokens": 5_000_000, "tool_calls": 5_000,
                   "kb_documents_processed": 500, "concurrent_executions": 3},
        "features": {"providers": ["http", "brave_search", "github", "slack"], "human_approval": True, "triggers": True},
    },
    {
        "key": "professional", "name": "Professional", "sort_order": 30,
        "description": "For organizations running many agents and workflows.",
        "limits": {"members": 50, "agents": 50, "workflows": 200, "knowledge_bases": 25, "documents": 2_500,
                   "storage_bytes": 20 * GB, "integrations": 25, "workflow_executions": 25_000,
                   "agent_executions": 25_000, "llm_tokens": 20_000_000, "embedding_tokens": 50_000_000,
                   "tool_calls": 100_000, "kb_documents_processed": 5_000, "concurrent_executions": 10},
        "features": {"providers": ALL_PROVIDERS, "human_approval": True, "triggers": True},
    },
    {
        "key": "enterprise", "name": "Enterprise", "sort_order": 40,
        "description": "Custom limits for large deployments (contact sales — not self-serve).",
        "limits": {k: None for k in ALL_LIMITS} | {"concurrent_executions": 50},
        "features": {"providers": ALL_PROVIDERS, "human_approval": True, "triggers": True},
    },
]


def validate_limits(limits: dict[str, Any]) -> dict[str, int | None]:
    """Raises ValueError on unknown keys / negative / non-integer values."""
    clean: dict[str, int | None] = {}
    for k, v in limits.items():
        if k not in ALL_LIMITS:
            raise ValueError(f"Unknown limit '{k}'")
        if v is None:
            clean[k] = None
        elif isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ValueError(f"Limit '{k}' must be a non-negative integer or null (unlimited)")
        else:
            clean[k] = v
    return clean


async def seed_plans(db: AsyncSession) -> int:
    """Insert missing default plans only (admin edits are never overwritten)."""
    existing = set((await db.execute(select(Plan.key))).scalars())
    n = 0
    for p in DEFAULT_PLANS:
        if p["key"] not in existing:
            db.add(Plan(key=p["key"], name=p["name"], description=p["description"], sort_order=p["sort_order"],
                        limits=p["limits"], features=p["features"], warning_thresholds=[80, 90], is_public=True))
            n += 1
    await db.flush()
    return n


@dataclass
class EffectivePlan:
    plan_key: str
    plan_name: str
    status: str
    limits: dict[str, int | None]
    features: dict[str, Any]
    thresholds: list[int]
    overrides: dict[str, Any]
    subscription_id: uuid.UUID | None
    effective_at: datetime | None

    def limit(self, resource: str) -> int | None:
        return self.limits.get(resource)

    def provider_allowed(self, provider: str) -> bool:
        providers = self.features.get("providers")
        return providers is None or provider in providers


async def get_plan_by_key(db: AsyncSession, key: str) -> Plan | None:
    return (await db.execute(select(Plan).where(Plan.key == key))).scalar_one_or_none()


async def get_current_subscription(db: AsyncSession, tenant_id: uuid.UUID) -> WorkspaceSubscription | None:
    return (await db.execute(select(WorkspaceSubscription).where(
        WorkspaceSubscription.tenant_id == tenant_id, WorkspaceSubscription.is_current.is_(True)))).scalar_one_or_none()


async def resolve_plan(db: AsyncSession, tenant_id: uuid.UUID) -> EffectivePlan:
    """The plan limits that apply to a workspace right now.

    * no subscription row (legacy/direct inserts): `LEGACY_DEFAULT_PLAN` (documented, default enterprise)
    * canceled or expired subscription: falls back to the free plan
    * `limit_overrides` (platform-admin set) win over plan limits"""
    settings = get_settings()
    sub = await get_current_subscription(db, tenant_id)
    plan: Plan | None = None
    status = "active"
    if sub is not None:
        plan = (await db.execute(select(Plan).where(Plan.id == sub.plan_id))).scalar_one_or_none()
        status = sub.status
        expired = sub.ends_at is not None and sub.ends_at <= datetime.now(UTC)
        if sub.status == "canceled" or expired:
            plan = await get_plan_by_key(db, "free")
            status = "canceled" if sub.status == "canceled" else "expired"
    if plan is None:
        plan = await get_plan_by_key(db, settings.legacy_default_plan)
    if plan is None:  # plans not seeded (should not happen after migration)
        d = next(x for x in DEFAULT_PLANS if x["key"] == settings.legacy_default_plan)
        plan = Plan(key=d["key"], name=d["name"], limits=d["limits"], features=d["features"], warning_thresholds=[80, 90])
    overrides = dict(sub.limit_overrides) if sub and sub.limit_overrides else {}
    limits = {**{k: None for k in ALL_LIMITS}, **(plan.limits or {}), **overrides}
    return EffectivePlan(plan.key, plan.name, status, limits, plan.features or {}, list(plan.warning_thresholds or [80, 90]),
                         overrides, sub.id if sub else None, sub.effective_at if sub else None)
