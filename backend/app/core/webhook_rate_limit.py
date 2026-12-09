"""Fixed-window rate limiter for public webhook ingress.

Redis-backed (shared across API instances) with an in-process fallback
if Redis is unreachable — webhook availability must not depend on the
limiter's backing store, and a degraded limiter still bounds per-process
abuse. Backend is selected by `WEBHOOK_RATE_LIMIT_BACKEND`.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict

from redis.asyncio import Redis

from app.core.config import get_settings

LOGGER = logging.getLogger("agentsphere.webhook_rate_limit")
WINDOW_SECONDS = 60

_memory: dict[str, tuple[int, int]] = defaultdict(lambda: (0, 0))
_redis: Redis | None = None


def reset_webhook_rate_limits() -> None:
    _memory.clear()


def _memory_hit(key: str, limit: int) -> tuple[bool, int]:
    bucket = int(time.time() // WINDOW_SECONDS)
    stored_bucket, count = _memory[key]
    if stored_bucket != bucket:
        count = 0
    count += 1
    _memory[key] = (bucket, count)
    retry_after = WINDOW_SECONDS - int(time.time() % WINDOW_SECONDS)
    return count <= limit, retry_after


async def _redis_hit(key: str, limit: int) -> tuple[bool, int]:
    global _redis
    if _redis is None:
        _redis = Redis.from_url(get_settings().redis_url, socket_timeout=0.5)
    bucket = int(time.time() // WINDOW_SECONDS)
    redis_key = f"agentsphere:whrl:{key}:{bucket}"
    pipe = _redis.pipeline()
    pipe.incr(redis_key)
    pipe.expire(redis_key, WINDOW_SECONDS * 2)
    count, _ = await pipe.execute()
    retry_after = WINDOW_SECONDS - int(time.time() % WINDOW_SECONDS)
    return int(count) <= limit, retry_after


async def hit(key: str, limit: int) -> tuple[bool, int]:
    """Registers one request under `key`. Returns (allowed, retry_after_s)."""
    if get_settings().webhook_rate_limit_backend == "redis":
        try:
            return await _redis_hit(key, limit)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("webhook rate limiter falling back to memory: %s", type(exc).__name__)
    return _memory_hit(key, limit)
