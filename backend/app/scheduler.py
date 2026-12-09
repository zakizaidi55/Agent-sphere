"""Optional standalone scheduler loop (`python -m app.scheduler`).

The ARQ worker already runs the same tick via cron, so this is only
needed to run scheduling in a dedicated process. Running it alongside
workers (or several copies) is safe: claims are row-locked and every
firing is idempotent.
"""

import asyncio
import logging

from app.core.config import get_settings
from app.services.trigger_scheduler import run_scheduler_tick

LOGGER = logging.getLogger("agentsphere.scheduler")


async def main() -> None:
    interval = get_settings().scheduler_poll_interval_seconds
    logging.basicConfig(level=logging.INFO)
    LOGGER.info("scheduler started (poll every %ss)", interval)
    while True:
        try:
            result = await run_scheduler_tick()
            if result.fired or result.skipped or result.failed or result.requeued:
                LOGGER.info("tick: %s", result)
        except Exception:  # noqa: BLE001
            LOGGER.exception("scheduler tick failed")
        await asyncio.sleep(interval)


if __name__ == "__main__":
    asyncio.run(main())
