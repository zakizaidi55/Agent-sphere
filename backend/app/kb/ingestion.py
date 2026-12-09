"""Document ingestion pipeline (runs inside the ARQ worker).

pending -> processing -> ready | failed, driven by `process_document`.

* Idempotent: jobs carry the document `revision`; a stale or duplicate job is
  a no-op. Re-processing replaces chunks atomically (delete + insert in one
  transaction) and, because chunk ids are content-derived, unchanged text keeps
  its ids.
* No DB transaction is held while parsing or calling the embedding provider
  (three short transactions: claim, [parse+chunk+embed], write).
* Parsing is CPU-bound and untrusted: it runs in a thread with a timeout.
* Embeddings are reused for identical text already stored for the tenant with
  the same model, so reprocessing/duplicate passages cost nothing."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import quota, usage
from app.billing.errors import QuotaError
from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.kb import parsing
from app.kb.chunking import ChunkConfig, chunk_segments, stable_chunk_id
from app.kb.embeddings import EmbeddingError, assert_column_dimensions, get_embedding_provider
from app.kb.errors import KbError, ParseError
from app.models.knowledge import KbChunk, KbDocument, KbDocumentBlob, KnowledgeBase

LOGGER = logging.getLogger("agentsphere.kb.ingestion")


def chunk_config_for(kb: KnowledgeBase) -> ChunkConfig:
    s = get_settings()
    cfg = kb.retrieval_settings or {}
    return ChunkConfig(
        strategy=cfg.get("chunkStrategy", "recursive"),
        size=int(cfg.get("chunkSize", s.kb_default_chunk_size)),
        overlap=int(cfg.get("chunkOverlap", s.kb_default_chunk_overlap)),
    ).validate()


async def _set_tenant(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    await db.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant_id)})


async def _fail(session_factory, tenant_id, document_id, revision, code: str, message: str) -> None:
    async with session_factory() as db:
        await _set_tenant(db, tenant_id)
        await db.execute(
            update(KbDocument)
            .where(KbDocument.id == document_id, KbDocument.tenant_id == tenant_id, KbDocument.revision == revision)
            .values(status="failed", error_code=code, error_message=message[:1000], processing_started_at=None)
        )
        await db.commit()


async def process_document(
    document_id: uuid.UUID, tenant_id: uuid.UUID, revision: int, *, session_factory=None
) -> dict[str, Any]:
    """Returns {"outcome": ..., ["retry_in": seconds]}."""
    session_factory = session_factory or AsyncSessionLocal
    settings = get_settings()

    # 1. claim ---------------------------------------------------------------
    async with session_factory() as db:
        await _set_tenant(db, tenant_id)
        doc = (await db.execute(
            select(KbDocument).where(KbDocument.id == document_id, KbDocument.tenant_id == tenant_id)
            .with_for_update(skip_locked=True)
        )).scalar_one_or_none()
        if doc is None:
            return {"outcome": "missing_or_locked"}
        if doc.revision != revision:
            return {"outcome": "stale"}
        if doc.status != "pending":
            return {"outcome": "skipped", "status": doc.status}
        kb = (await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == doc.knowledge_base_id))).scalar_one_or_none()
        blob = (await db.execute(select(KbDocumentBlob.content).where(KbDocumentBlob.document_id == doc.id))).scalar_one_or_none()
        if kb is None or blob is None:
            doc.status, doc.error_code, doc.error_message = "failed", "source_missing", "The stored file is missing"
            await db.commit()
            return {"outcome": "failed"}
        # Plan enforcement at the start of work: one processed document per (document, revision);
        # retries of the same revision are not counted again (idempotency key).
        try:
            await quota.consume(db, tenant_id, "kb_documents_processed", 1, key=f"kbproc:{doc.id}:{revision}",
                                resource_id=str(doc.id), metadata={"extension": doc.extension})
            await quota.check_remaining(db, tenant_id, "embedding_tokens", 1)
        except QuotaError as exc:
            await db.rollback()
            await _set_tenant(db, tenant_id)
            await db.execute(update(KbDocument).where(KbDocument.id == document_id, KbDocument.revision == revision)
                             .values(status="failed", error_code=exc.code, error_message=exc.message[:1000]))
            await db.commit()
            return {"outcome": "failed", "code": exc.code}
        doc.status = "processing"
        doc.attempts += 1
        doc.processing_started_at = datetime.now(UTC)
        doc.error_code = doc.error_message = None
        attempts, ext = doc.attempts, doc.extension
        try:
            cfg = chunk_config_for(kb)
        except KbError as exc:
            doc.status, doc.error_code, doc.error_message = "failed", exc.code, exc.message
            await db.commit()
            return {"outcome": "failed"}
        data = bytes(blob)
        kb_id = kb.id
        await db.commit()

    # 2. parse + chunk + embed (no DB transaction) ---------------------------
    try:
        parsed = await asyncio.wait_for(
            asyncio.to_thread(parsing.extract, ext, data), timeout=settings.kb_parse_timeout_seconds
        )
        drafts = chunk_segments(parsed.segments, cfg)
        if not drafts:
            raise ParseError("empty_document", "No text could be extracted from the document")
        if len(drafts) > settings.kb_max_chunks_per_document:
            raise ParseError("too_many_chunks", "The document produces more chunks than the configured limit")
        provider = get_embedding_provider()
        async with session_factory() as db:
            await _set_tenant(db, tenant_id)
            await assert_column_dimensions(db)
            hashes = list({d.content_hash for d in drafts})
            rows = (await db.execute(text(
                "SELECT DISTINCT ON (content_hash) content_hash, embedding::text FROM kb_chunks "
                "WHERE tenant_id = :t AND embedding_model = :m AND content_hash = ANY(:h)"
            ), {"t": tenant_id, "m": provider.model, "h": hashes})).all()
        known = {h: [float(x) for x in v.strip("[]").split(",")] for h, v in rows}
        missing = sorted({d.text for d in drafts if d.content_hash not in known})
        if missing:
            vectors = await provider.embed(missing)
            by_text = dict(zip(missing, vectors))
        else:
            by_text = {}
        embeddings = [known.get(d.content_hash) or by_text[d.text] for d in drafts]
    except asyncio.TimeoutError:
        await _fail(session_factory, tenant_id, document_id, revision, "parse_timeout", "Parsing timed out")
        return {"outcome": "failed"}
    except (ParseError, KbError) as exc:
        await _fail(session_factory, tenant_id, document_id, revision, exc.code, exc.message)
        return {"outcome": "failed", "code": exc.code}
    except EmbeddingError as exc:
        if exc.retryable and attempts < settings.kb_max_processing_attempts:
            async with session_factory() as db:  # release the claim; the job will be retried
                await _set_tenant(db, tenant_id)
                await db.execute(update(KbDocument).where(
                    KbDocument.id == document_id, KbDocument.revision == revision).values(
                    status="pending", error_code=exc.code, error_message=str(exc)[:500]))
                await db.commit()
            return {"outcome": "retry", "retry_in": min(30 * attempts, 300)}
        await _fail(session_factory, tenant_id, document_id, revision, exc.code, str(exc))
        return {"outcome": "failed", "code": exc.code}

    # 3. write ---------------------------------------------------------------
    async with session_factory() as db:
        await _set_tenant(db, tenant_id)
        doc = (await db.execute(
            select(KbDocument).where(KbDocument.id == document_id, KbDocument.tenant_id == tenant_id).with_for_update()
        )).scalar_one_or_none()
        if doc is None or doc.revision != revision:
            return {"outcome": "stale"}  # deleted or re-queued while we worked
        await db.execute(delete(KbChunk).where(KbChunk.document_id == document_id))
        rows_to_insert = [
            {
                "id": stable_chunk_id(document_id, cfg.strategy, d), "tenant_id": tenant_id,
                "knowledge_base_id": kb_id, "document_id": document_id, "chunk_index": d.index,
                "content": d.text, "content_hash": d.content_hash, "page_start": d.page_start,
                "page_end": d.page_end, "section": d.section, "char_count": len(d.text),
                "chunk_metadata": {"filename": doc.filename, "strategy": cfg.strategy,
                                   "warnings": parsed.warnings} if d.index == 0 else {"filename": doc.filename},
                "embedding": emb, "embedding_model": provider.model,
            }
            for d, emb in zip(drafts, embeddings)
        ]
        for i in range(0, len(rows_to_insert), 200):
            await db.execute(insert(KbChunk), rows_to_insert[i:i + 200])
        if missing:  # embeddings were actually generated for this document: meter them (idempotent per revision)
            reported = getattr(provider, "last_usage_tokens", None)
            tokens = reported if reported is not None else usage.estimate_tokens(*missing)
            await usage.record_usage(
                db, tenant_id, "embedding_tokens", tokens, key=f"kbemb:{document_id}:{revision}",
                source="provider" if reported is not None else "estimated", unit="tokens",
                resource_id=str(document_id), metadata={"purpose": "document", "model": provider.model,
                                                        "chunks": len(missing)},
                cost_usd=usage.embedding_cost_usd(tokens))
        doc.status = "ready"
        doc.chunk_count = len(drafts)
        doc.char_count = parsed.char_count
        doc.page_count = parsed.page_count
        doc.embedding_model = provider.model
        doc.error_code = doc.error_message = None
        doc.processed_at = datetime.now(UTC)
        doc.processing_started_at = None
        await db.commit()
    return {"outcome": "ready", "chunks": len(drafts)}
