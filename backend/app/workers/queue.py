from __future__ import annotations

from urllib.parse import urlparse

from arq.connections import ArqRedis, RedisSettings, create_pool

from app.core.config import get_settings


def redis_settings_from_url(redis_url: str) -> RedisSettings:
    parsed = urlparse(redis_url)
    if parsed.scheme not in {"redis", "rediss"}:
        raise ValueError(f"Unsupported redis URL scheme: {parsed.scheme!r}")

    db = 0
    if parsed.path and parsed.path != "/":
        db = int(parsed.path.strip("/"))

    return RedisSettings(
        host=parsed.hostname or "localhost",
        port=parsed.port or 6379,
        database=db,
        password=parsed.password,
        ssl=parsed.scheme == "rediss",
    )


async def create_arq_pool() -> ArqRedis:
    settings = get_settings()
    return await create_pool(redis_settings_from_url(settings.redis_url))


async def enqueue_workflow_execution_job(
    execution_id: str,
    *,
    tenant_id: str,
    job_id: str,
) -> None:
    redis = await create_arq_pool()
    try:
        await redis.enqueue_job(
            "process_workflow_execution_job",
            execution_id,
            tenant_id,
            _job_id=job_id,
            _queue_name=get_settings().workflow_queue_name,
        )
    finally:
        await redis.aclose()


async def enqueue_document_job(document_id: str, *, tenant_id: str, revision: int) -> None:
    """Deterministic job id => re-enqueueing the same revision is a no-op."""
    redis = await create_arq_pool()
    try:
        await redis.enqueue_job(
            "process_document_job",
            document_id,
            tenant_id,
            revision,
            _job_id=f"kbdoc:{document_id}:{revision}",
            _queue_name=get_settings().workflow_queue_name,
        )
    finally:
        await redis.aclose()
