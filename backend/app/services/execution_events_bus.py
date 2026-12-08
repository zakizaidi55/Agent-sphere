from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from redis.asyncio import Redis

from app.core.config import get_settings


def _channel_name(tenant_id: str) -> str:
    return f"execution-events:{tenant_id}"


async def publish_execution_event(tenant_id: str, payload: dict[str, Any]) -> None:
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    try:
        await redis.publish(_channel_name(tenant_id), json.dumps(payload, default=str))
    finally:
        await redis.aclose()


async def subscribe_execution_events(tenant_id: str) -> AsyncIterator[dict[str, Any]]:
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    pubsub = redis.pubsub(ignore_subscribe_messages=True)
    await pubsub.subscribe(_channel_name(tenant_id))
    try:
        while True:
            message = await pubsub.get_message(timeout=15.0)
            if not message:
                yield {"event_type": "heartbeat"}
                continue
            data = message.get("data")
            if not isinstance(data, str):
                continue
            try:
                decoded = json.loads(data)
            except json.JSONDecodeError:
                continue
            if isinstance(decoded, dict):
                yield decoded
    finally:
        await pubsub.unsubscribe(_channel_name(tenant_id))
        await pubsub.aclose()
        await redis.aclose()
