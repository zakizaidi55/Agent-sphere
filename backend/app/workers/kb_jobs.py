"""ARQ jobs for knowledge-base document processing."""

from __future__ import annotations

import uuid
from typing import Any

from arq import cron
from arq.worker import Retry

from app.kb.ingestion import process_document
from app.kb.service import sweep_stranded


async def process_document_job(ctx: dict[str, Any], document_id: str, tenant_id: str, revision: int) -> dict[str, Any]:
    result = await process_document(uuid.UUID(document_id), uuid.UUID(tenant_id), int(revision))
    if result.get("outcome") == "retry":
        raise Retry(defer=result["retry_in"])
    return result


async def kb_maintenance_job(ctx: dict[str, Any]) -> dict[str, int]:
    return await sweep_stranded()


def build_kb_cron_jobs() -> list:
    return [cron(kb_maintenance_job, second={0}, run_at_startup=False, unique=True, timeout=60, max_tries=1)]
