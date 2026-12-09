"""ARQ cron entry for approvals: durable expiry, expiring-soon warnings and
notification outbox processing. Safe to run in every worker (row-locked)."""

from __future__ import annotations

from typing import Any

from arq import cron

from app.core.config import get_settings
from app.services.approval_service import expire_due, notify_expiring_soon
from app.services.notifications import process_outbox


async def approval_maintenance_job(ctx: dict[str, Any]) -> dict[str, int]:
    expired = await expire_due()
    expiring = await notify_expiring_soon()
    notified = await process_outbox()
    return {"expired": expired, "expiring": expiring, "outbox_processed": notified}


def build_approval_cron_jobs() -> list:
    step = max(1, min(get_settings().scheduler_poll_interval_seconds, 30))
    return [
        cron(
            approval_maintenance_job,
            second=set(range(0, 60, step)),
            run_at_startup=True,
            unique=True,
            timeout=60,
            max_tries=1,
        )
    ]
