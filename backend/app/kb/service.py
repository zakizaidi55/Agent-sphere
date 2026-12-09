"""Knowledge-base management: CRUD, uploads, reprocessing, statistics."""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import usage
from app.billing.quota import check_static
from app.core.audit import record_audit_event
from app.core.config import get_settings
from app.kb import parsing
from app.kb.chunking import ChunkConfig
from app.kb.errors import KbError
from app.kb.retrieval import RetrievalParams
from app.models.agent import Agent, AgentKnowledgeBase, AgentVersion
from app.models.knowledge import KbChunk, KbDocument, KbDocumentBlob, KnowledgeBase

LOGGER = logging.getLogger("agentsphere.kb")
SETTING_KEYS = {"chunkStrategy", "chunkSize", "chunkOverlap", "topK", "similarityThreshold", "rerank"}


async def commit(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Commit and re-apply the transaction-local tenant context (RLS)."""
    await db.commit()
    await db.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant_id)})


def validate_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(raw or {})
    unknown = set(raw) - SETTING_KEYS
    if unknown:
        raise KbError("invalid_settings", f"Unknown retrieval settings: {sorted(unknown)}", 422)
    s = get_settings()
    ChunkConfig(
        strategy=raw.get("chunkStrategy", "recursive"),
        size=int(raw.get("chunkSize", s.kb_default_chunk_size)),
        overlap=int(raw.get("chunkOverlap", s.kb_default_chunk_overlap)),
    ).validate()
    RetrievalParams.resolve(raw)  # validates topK / threshold / rerank
    return raw


async def get_kb(db: AsyncSession, tenant_id: uuid.UUID, kb_id: uuid.UUID) -> KnowledgeBase:
    kb = (await db.execute(select(KnowledgeBase).where(
        KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == tenant_id))).scalar_one_or_none()
    if kb is None:
        raise KbError("not_found", "Knowledge base not found", 404)
    return kb


async def get_document(db: AsyncSession, tenant_id: uuid.UUID, kb_id: uuid.UUID, doc_id: uuid.UUID) -> KbDocument:
    doc = (await db.execute(select(KbDocument).where(
        KbDocument.id == doc_id, KbDocument.knowledge_base_id == kb_id,
        KbDocument.tenant_id == tenant_id))).scalar_one_or_none()
    if doc is None:
        raise KbError("not_found", "Document not found", 404)
    return doc


async def create_kb(db, *, tenant_id, user_id, name: str, description: str | None, settings: dict | None) -> KnowledgeBase:
    cfg = validate_settings(settings)
    await check_static(db, tenant_id, "knowledge_bases")
    kb = KnowledgeBase(tenant_id=tenant_id, name=name.strip(), description=description, retrieval_settings=cfg,
                       created_by=user_id, enabled=True)
    db.add(kb)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise KbError("duplicate_name", "A knowledge base with this name already exists", 409) from exc
    await record_audit_event(db, action="knowledge_base.created", resource_type="knowledge_base",
                             resource_id=str(kb.id), tenant_id=tenant_id, user_id=user_id, metadata={"name": kb.name})
    return kb


async def stats_for(db: AsyncSession, tenant_id: uuid.UUID, kb_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    out = {k: {"documentCount": 0, "readyCount": 0, "pendingCount": 0, "processingCount": 0, "failedCount": 0,
               "chunkCount": 0, "storageBytes": 0, "lastProcessedAt": None} for k in kb_ids}
    if not kb_ids:
        return out
    rows = (await db.execute(
        select(KbDocument.knowledge_base_id, KbDocument.status, func.count(), func.coalesce(func.sum(KbDocument.size_bytes), 0),
               func.coalesce(func.sum(KbDocument.chunk_count), 0), func.max(KbDocument.processed_at))
        .where(KbDocument.tenant_id == tenant_id, KbDocument.knowledge_base_id.in_(kb_ids))
        .group_by(KbDocument.knowledge_base_id, KbDocument.status))).all()
    for kb_id, status, n, size, chunks, last in rows:
        s = out[kb_id]
        s["documentCount"] += n
        s["storageBytes"] += int(size)
        s["chunkCount"] += int(chunks)
        s[f"{status}Count"] = s.get(f"{status}Count", 0) + n
        if last and (s["lastProcessedAt"] is None or last > s["lastProcessedAt"]):
            s["lastProcessedAt"] = last
    for s in out.values():
        s["status"] = derive_status(s)
    return out


def derive_status(s: dict[str, Any]) -> str:
    if s["documentCount"] == 0:
        return "empty"
    if s["pendingCount"] or s["processingCount"]:
        return "processing"
    if s["failedCount"] and not s["readyCount"]:
        return "error"
    if s["failedCount"]:
        return "partial"
    return "ready"


async def tenant_storage_bytes(db: AsyncSession, tenant_id: uuid.UUID) -> int:
    return int((await db.execute(select(func.coalesce(func.sum(KbDocument.size_bytes), 0)).where(
        KbDocument.tenant_id == tenant_id))).scalar_one())


async def upload_document(
    db: AsyncSession, *, tenant_id: uuid.UUID, user_id: uuid.UUID, kb: KnowledgeBase,
    filename: str | None, content_type: str | None, data: bytes,
) -> KbDocument:
    s = get_settings()
    name, ext, mime = parsing.validate_upload(filename, content_type, data)
    digest = hashlib.sha256(data).hexdigest()

    # plan quotas (documents + storage) are checked under a per-workspace lock, right before the insert
    await check_static(db, tenant_id, "documents", 1)
    await check_static(db, tenant_id, "storage_bytes", len(data))
    count = (await db.execute(select(func.count()).select_from(KbDocument).where(
        KbDocument.knowledge_base_id == kb.id))).scalar_one()
    if count >= s.kb_max_documents_per_kb:
        raise KbError("document_limit", f"This knowledge base already has {count} documents (limit)", 409)
    if await tenant_storage_bytes(db, tenant_id) + len(data) > s.kb_max_storage_bytes_per_tenant:
        raise KbError("storage_quota", "The organization's knowledge storage quota would be exceeded", 413)
    dup = (await db.execute(select(KbDocument.id, KbDocument.filename).where(
        KbDocument.knowledge_base_id == kb.id, KbDocument.content_hash == digest))).first()
    if dup:
        err = KbError("duplicate_document", f"This exact file was already uploaded as '{dup.filename}'", 409)
        err.document_id = dup.id  # type: ignore[attr-defined]
        raise err

    doc = KbDocument(tenant_id=tenant_id, knowledge_base_id=kb.id, filename=name, extension=ext, mime_type=mime,
                     size_bytes=len(data), content_hash=digest, status="pending", revision=1, created_by=user_id)
    db.add(doc)
    try:
        await db.flush()
    except IntegrityError as exc:  # concurrent identical upload
        await db.rollback()
        raise KbError("duplicate_document", "This exact file was already uploaded", 409) from exc
    db.add(KbDocumentBlob(document_id=doc.id, tenant_id=tenant_id, content=data))
    await usage.record_usage(db, tenant_id, "storage_bytes_delta", len(data), key=f"docadd:{doc.id}", unit="bytes",
                             resource_id=str(doc.id), user_id=user_id, metadata={"extension": ext})
    await record_audit_event(db, action="knowledge_document.uploaded", resource_type="kb_document",
                             resource_id=str(doc.id), tenant_id=tenant_id, user_id=user_id,
                             metadata={"knowledge_base_id": str(kb.id), "filename": name, "size": len(data)})
    await db.flush()
    return doc


async def enqueue(doc: KbDocument) -> bool:
    """Best-effort enqueue after commit; the maintenance sweep recovers misses."""
    from app.workers.queue import enqueue_document_job

    try:
        await enqueue_document_job(str(doc.id), tenant_id=str(doc.tenant_id), revision=doc.revision)
        return True
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("document enqueue failed (%s); the sweeper will retry", type(exc).__name__)
        return False


async def request_reprocess(db: AsyncSession, *, tenant_id, user_id, doc: KbDocument) -> KbDocument:
    s = get_settings()
    if doc.status == "processing" and doc.processing_started_at and \
            doc.processing_started_at > datetime.now(UTC) - timedelta(seconds=s.kb_stale_processing_seconds):
        raise KbError("already_processing", "The document is being processed right now", 409)
    doc.status = "pending"
    doc.revision += 1
    doc.attempts = 0
    doc.error_code = doc.error_message = None
    doc.processing_started_at = None
    await record_audit_event(db, action="knowledge_document.reprocess", resource_type="kb_document",
                             resource_id=str(doc.id), tenant_id=tenant_id, user_id=user_id, metadata={})
    await db.flush()
    return doc


async def delete_document(db: AsyncSession, *, tenant_id, user_id, doc: KbDocument) -> None:
    await db.execute(delete(KbDocument).where(KbDocument.id == doc.id, KbDocument.tenant_id == tenant_id))
    await usage.record_usage(db, tenant_id, "storage_bytes_delta", -doc.size_bytes, key=f"docdel:{doc.id}",
                             unit="bytes", resource_id=str(doc.id), user_id=user_id, warn=False)
    await record_audit_event(db, action="knowledge_document.deleted", resource_type="kb_document",
                             resource_id=str(doc.id), tenant_id=tenant_id, user_id=user_id,
                             metadata={"filename": doc.filename, "knowledge_base_id": str(doc.knowledge_base_id)})


async def delete_kb(db: AsyncSession, *, tenant_id, user_id, kb: KnowledgeBase) -> dict[str, int]:
    chunks = (await db.execute(select(func.count()).select_from(KbChunk).where(KbChunk.knowledge_base_id == kb.id))).scalar_one()
    docs = (await db.execute(select(func.count()).select_from(KbDocument).where(KbDocument.knowledge_base_id == kb.id))).scalar_one()
    await db.execute(delete(KnowledgeBase).where(KnowledgeBase.id == kb.id, KnowledgeBase.tenant_id == tenant_id))
    await record_audit_event(db, action="knowledge_base.deleted", resource_type="knowledge_base",
                             resource_id=str(kb.id), tenant_id=tenant_id, user_id=user_id,
                             metadata={"name": kb.name, "documents": docs, "chunks": chunks})
    return {"documents": docs, "chunks": chunks}


async def assigned_agents(db: AsyncSession, tenant_id: uuid.UUID, kb_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(Agent.id, Agent.name, func.count(AgentKnowledgeBase.id))
        .join(AgentVersion, AgentVersion.agent_id == Agent.id)
        .join(AgentKnowledgeBase, AgentKnowledgeBase.agent_version_id == AgentVersion.id)
        .where(AgentKnowledgeBase.knowledge_base_id == kb_id, AgentKnowledgeBase.tenant_id == tenant_id)
        .group_by(Agent.id, Agent.name))).all()
    return [{"agentId": str(r[0]), "name": r[1], "versions": r[2]} for r in rows]


async def sweep_stranded() -> dict[str, int]:
    """Cron: re-queue documents whose job was lost; fail ones stuck processing."""
    from app.core.database import AdminSessionLocal

    s = get_settings()
    now = datetime.now(UTC)
    requeued = failed = 0
    to_enqueue: list[KbDocument] = []
    async with AdminSessionLocal() as db:
        rows = (await db.execute(select(KbDocument).where(
            ((KbDocument.status == "pending") & (KbDocument.updated_at < now - timedelta(seconds=s.kb_stranded_pending_seconds)))
            | ((KbDocument.status == "processing") & (KbDocument.processing_started_at < now - timedelta(seconds=s.kb_stale_processing_seconds)))
        ).with_for_update(skip_locked=True).limit(100))).scalars().all()
        for doc in rows:
            if doc.attempts >= s.kb_max_processing_attempts and doc.status == "processing":
                doc.status, doc.error_code, doc.error_message = "failed", "processing_timeout", "Processing did not finish"
                failed += 1
                continue
            doc.status = "pending"
            doc.revision += 1
            doc.processing_started_at = None
            to_enqueue.append(doc)
        await db.commit()
        for doc in to_enqueue:
            if await enqueue(doc):
                requeued += 1
    return {"requeued": requeued, "failed": failed}
