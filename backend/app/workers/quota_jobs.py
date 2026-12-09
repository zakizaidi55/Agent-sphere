"""Cron: expire abandoned quota reservations / concurrency leases (they already stopped
counting at their expiry time; this only tidies the table and keeps history honest)."""

from __future__ import annotations

from typing import Any

from arq import cron

from app.billing.quota import expire_stale


async def quota_maintenance_job(ctx: dict[str, Any]) -> dict[str, int]:
    return {"expired": await expire_stale()}


def build_quota_cron_jobs() -> list:
    return [cron(quota_maintenance_job, second={30}, run_at_startup=False, unique=True, timeout=60, max_tries=1)]
