"""ARQ cron entry: runs the scheduler tick inside the existing worker."""

from __future__ import annotations

from typing import Any

from arq import cron

from app.core.config import get_settings
from app.services.trigger_scheduler import run_scheduler_tick


async def scheduler_tick_job(ctx: dict[str, Any]) -> dict[str, int]:
    result = await run_scheduler_tick()
    return {
        "fired": result.fired,
        "skipped": result.skipped,
        "failed": result.failed,
        "requeued": result.requeued,
    }


def build_cron_jobs() -> list:
    step = max(1, min(get_settings().scheduler_poll_interval_seconds, 30))
    return [
        cron(
            scheduler_tick_job,
            second=set(range(0, 60, step)),
            run_at_startup=True,
            unique=True,
            timeout=60,
            max_tries=1,
        )
    ]
