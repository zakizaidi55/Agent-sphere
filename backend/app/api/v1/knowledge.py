"""Knowledge bases, documents, chunks and retrieval testing."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.authorization import require_permission
from app.core.config import get_settings
from app.core.database import get_db
from app.core.tenant_context import TenantContext
from app.kb import parsing
from app.kb import service as svc
from app.kb.embeddings import EmbeddingError, get_embedding_provider
from app.kb.errors import KbError
from app.kb.retrieval import RetrievalParams, retrieve
from app.kb.citations import format_results
from app.models.knowledge import KbChunk, KbDocument, KnowledgeBase

router = APIRouter(prefix="/knowledge-bases", tags=["knowledge"])


def _http(exc: KbError) -> HTTPException:
    detail: Any = exc.message
    if getattr(exc, "document_id", None):
        detail = {"code": exc.code, "message": exc.message, "documentId": str(exc.document_id)}
    return HTTPException(status_code=exc.status_code, detail=detail)


class KbCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    retrievalSettings: dict[str, Any] = Field(default_factory=dict)


class KbUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    enabled: bool | None = None
    retrievalSettings: dict[str, Any] | None = None


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    topK: int | None = Field(default=None, ge=1, le=100)
    similarityThreshold: float | None = Field(default=None, ge=0, le=1)
    documentIds: list[uuid.UUID] | None = None


def _kb_read(kb: KnowledgeBase, stats: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": kb.id, "name": kb.name, "description": kb.description, "enabled": kb.enabled,
        "retrievalSettings": kb.retrieval_settings, "createdBy": kb.created_by,
        "createdAt": kb.created_at, "updatedAt": kb.updated_at, **stats,
    }


def _doc_read(d: KbDocument) -> dict[str, Any]:
    return {
        "id": d.id, "knowledgeBaseId": d.knowledge_base_id, "filename": d.filename, "extension": d.extension,
        "mimeType": d.mime_type, "sizeBytes": d.size_bytes, "status": d.status, "errorCode": d.error_code,
        "errorMessage": d.error_message, "pageCount": d.page_count, "chunkCount": d.chunk_count,
        "charCount": d.char_count, "embeddingModel": d.embedding_model, "attempts": d.attempts,
        "createdAt": d.created_at, "processedAt": d.processed_at, "createdBy": d.created_by,
    }


@router.get("/config")
async def kb_config(tenant_ctx: TenantContext = Depends(require_permission("knowledge:read"))) -> dict[str, Any]:
    s = get_settings()
    try:
        p = get_embedding_provider()
        emb = {"provider": p.name, "model": p.model, "dimensions": p.dimensions, "configured": True, "error": None}
    except EmbeddingError as exc:
        emb = {"provider": s.embedding_provider, "model": s.embedding_model, "dimensions": s.embedding_dimensions,
               "configured": False, "error": str(exc)}
    return {
        "embedding": emb,
        "supportedExtensions": parsing.SUPPORTED_EXTENSIONS,
        "maxFileBytes": s.kb_max_file_bytes,
        "maxDocumentsPerKnowledgeBase": s.kb_max_documents_per_kb,
        "ocr": {"supported": False, "note": "Scanned/image-only PDFs cannot be indexed (no OCR)."},
        "defaults": {"chunkSize": s.kb_default_chunk_size, "chunkOverlap": s.kb_default_chunk_overlap,
                     "chunkStrategy": "recursive", "topK": 5, "similarityThreshold": 0.3, "rerank": "none"},
        "maxTopK": s.kb_search_max_top_k,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_kb(
    payload: KbCreate, db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("knowledge:write")),
):
    try:
        kb = await svc.create_kb(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id, name=payload.name,
                                 description=payload.description, settings=payload.retrievalSettings)
    except KbError as exc:
        raise _http(exc) from exc
    await svc.commit(db, ctx.tenant_id)
    await db.refresh(kb)
    stats = (await svc.stats_for(db, ctx.tenant_id, [kb.id]))[kb.id]
    return _kb_read(kb, stats)


@router.get("")
async def list_kbs(db: AsyncSession = Depends(get_db),
                   ctx: TenantContext = Depends(require_permission("knowledge:read"))):
    kbs = (await db.execute(select(KnowledgeBase).where(KnowledgeBase.tenant_id == ctx.tenant_id)
                            .order_by(KnowledgeBase.created_at.desc()))).scalars().all()
    stats = await svc.stats_for(db, ctx.tenant_id, [k.id for k in kbs])
    return {"items": [_kb_read(k, stats[k.id]) for k in kbs]}


@router.get("/{kb_id}")
async def get_kb(kb_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                 ctx: TenantContext = Depends(require_permission("knowledge:read"))):
    try:
        kb = await svc.get_kb(db, ctx.tenant_id, kb_id)
    except KbError as exc:
        raise _http(exc) from exc
    stats = (await svc.stats_for(db, ctx.tenant_id, [kb.id]))[kb.id]
    out = _kb_read(kb, stats)
    out["assignedAgents"] = await svc.assigned_agents(db, ctx.tenant_id, kb.id)
    return out


@router.patch("/{kb_id}")
async def update_kb(kb_id: uuid.UUID, payload: KbUpdate, db: AsyncSession = Depends(get_db),
                    ctx: TenantContext = Depends(require_permission("knowledge:write"))):
    try:
        kb = await svc.get_kb(db, ctx.tenant_id, kb_id)
        reprocess = False
        if payload.name is not None:
            kb.name = payload.name.strip()
        if payload.description is not None:
            kb.description = payload.description
        if payload.enabled is not None:
            kb.enabled = payload.enabled
        if payload.retrievalSettings is not None:
            new = svc.validate_settings(payload.retrievalSettings)
            chunk_keys = ("chunkStrategy", "chunkSize", "chunkOverlap")
            reprocess = any(new.get(k) != (kb.retrieval_settings or {}).get(k) for k in chunk_keys)
            kb.retrieval_settings = new
        await record_audit_event(db, action="knowledge_base.updated", resource_type="knowledge_base",
                                 resource_id=str(kb.id), tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                                 metadata={"fields": sorted(payload.model_fields_set)})
        await db.flush()
    except KbError as exc:
        raise _http(exc) from exc
    except Exception as exc:  # unique name violation
        if "uq_knowledge_base_name" in str(exc):
            await db.rollback()
            raise HTTPException(status_code=409, detail="A knowledge base with this name already exists") from exc
        raise
    await svc.commit(db, ctx.tenant_id)
    await db.refresh(kb)
    stats = (await svc.stats_for(db, ctx.tenant_id, [kb.id]))[kb.id]
    out = _kb_read(kb, stats)
    out["reprocessRecommended"] = bool(reprocess and stats["documentCount"])
    return out


@router.delete("/{kb_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_kb(kb_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                    ctx: TenantContext = Depends(require_permission("knowledge:delete"))):
    try:
        kb = await svc.get_kb(db, ctx.tenant_id, kb_id)
    except KbError as exc:
        raise _http(exc) from exc
    await svc.delete_kb(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id, kb=kb)
    await svc.commit(db, ctx.tenant_id)


# ------------------------------------------------------------------ documents


@router.post("/{kb_id}/documents", status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    kb_id: uuid.UUID, file: UploadFile = File(...), db: AsyncSession = Depends(get_db),
    ctx: TenantContext = Depends(require_permission("knowledge:write")),
):
    limit = get_settings().kb_max_file_bytes
    data = await file.read(limit + 1)  # never buffer more than limit+1 bytes
    try:
        kb = await svc.get_kb(db, ctx.tenant_id, kb_id)
        doc = await svc.upload_document(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id, kb=kb,
                                        filename=file.filename, content_type=file.content_type, data=data)
    except KbError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await svc.commit(db, ctx.tenant_id)
    await db.refresh(doc)
    await svc.enqueue(doc)
    return _doc_read(doc)


@router.get("/{kb_id}/documents")
async def list_documents(
    kb_id: uuid.UUID, status_: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db), ctx: TenantContext = Depends(require_permission("knowledge:read")),
):
    try:
        await svc.get_kb(db, ctx.tenant_id, kb_id)
    except KbError as exc:
        raise _http(exc) from exc
    conds = [KbDocument.tenant_id == ctx.tenant_id, KbDocument.knowledge_base_id == kb_id]
    if status_:
        conds.append(KbDocument.status == status_)
    total = (await db.execute(select(func.count()).select_from(KbDocument).where(*conds))).scalar_one()
    rows = (await db.execute(select(KbDocument).where(*conds).order_by(KbDocument.created_at.desc())
                             .limit(limit).offset(offset))).scalars().all()
    return {"items": [_doc_read(d) for d in rows], "total": total}


@router.get("/{kb_id}/documents/{doc_id}")
async def get_document(kb_id: uuid.UUID, doc_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                       ctx: TenantContext = Depends(require_permission("knowledge:read"))):
    try:
        return _doc_read(await svc.get_document(db, ctx.tenant_id, kb_id, doc_id))
    except KbError as exc:
        raise _http(exc) from exc


@router.delete("/{kb_id}/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(kb_id: uuid.UUID, doc_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                          ctx: TenantContext = Depends(require_permission("knowledge:write"))):
    try:
        doc = await svc.get_document(db, ctx.tenant_id, kb_id, doc_id)
    except KbError as exc:
        raise _http(exc) from exc
    await svc.delete_document(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id, doc=doc)
    await svc.commit(db, ctx.tenant_id)


@router.post("/{kb_id}/documents/{doc_id}/reprocess", status_code=status.HTTP_202_ACCEPTED)
async def reprocess_document(kb_id: uuid.UUID, doc_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                             ctx: TenantContext = Depends(require_permission("knowledge:write"))):
    try:
        doc = await svc.get_document(db, ctx.tenant_id, kb_id, doc_id)
        await svc.request_reprocess(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id, doc=doc)
    except KbError as exc:
        raise _http(exc) from exc
    await svc.commit(db, ctx.tenant_id)
    await db.refresh(doc)
    await svc.enqueue(doc)
    return _doc_read(doc)


@router.get("/{kb_id}/documents/{doc_id}/chunks")
async def list_chunks(kb_id: uuid.UUID, doc_id: uuid.UUID, limit: int = Query(default=20, ge=1, le=100),
                      offset: int = Query(default=0, ge=0), db: AsyncSession = Depends(get_db),
                      ctx: TenantContext = Depends(require_permission("knowledge:read"))):
    try:
        await svc.get_document(db, ctx.tenant_id, kb_id, doc_id)
    except KbError as exc:
        raise _http(exc) from exc
    conds = [KbChunk.tenant_id == ctx.tenant_id, KbChunk.document_id == doc_id]
    total = (await db.execute(select(func.count()).select_from(KbChunk).where(*conds))).scalar_one()
    rows = (await db.execute(select(KbChunk).where(*conds).order_by(KbChunk.chunk_index).limit(limit).offset(offset))).scalars().all()
    return {"total": total, "items": [
        {"id": c.id, "chunkIndex": c.chunk_index, "content": c.content, "pageStart": c.page_start,
         "pageEnd": c.page_end, "section": c.section, "charCount": c.char_count,
         "embeddingModel": c.embedding_model} for c in rows]}


@router.post("/{kb_id}/search")
async def search_kb(kb_id: uuid.UUID, payload: SearchRequest, db: AsyncSession = Depends(get_db),
                    ctx: TenantContext = Depends(require_permission("knowledge:read"))):
    """Test retrieval against one knowledge base (same service agents use)."""
    try:
        kb = await svc.get_kb(db, ctx.tenant_id, kb_id)
        params = RetrievalParams.resolve(kb.retrieval_settings, {
            "topK": payload.topK, "similarityThreshold": payload.similarityThreshold,
            "documentIds": [str(d) for d in payload.documentIds] if payload.documentIds else None})
        result = await retrieve(db, tenant_id=ctx.tenant_id, knowledge_base_ids=[kb.id],
                                query=payload.query, params=params)
        await db.commit()  # persist the embedding usage recorded for this query
    except KbError as exc:
        raise _http(exc) from exc
    except EmbeddingError as exc:
        raise HTTPException(status_code=503 if exc.retryable else 502, detail=str(exc)) from exc
    return {
        "query": payload.query, "threshold": params.threshold, "topK": params.top_k,
        "embeddingModel": result.embedding_model,
        "results": format_results(result.results, offset=0),
        "enabled": kb.enabled,
    }
