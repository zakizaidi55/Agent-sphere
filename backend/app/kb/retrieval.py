"""Reusable RAG retrieval service.

Isolation is enforced **inside the SQL statement**: every query constrains
`tenant_id` and `knowledge_base_id = ANY(authorised ids)` (and the document
must belong to the same tenant and be `ready`). Nothing is fetched across
tenants and filtered afterwards; PostgreSQL RLS is a second, independent layer.
Only chunks at or above the similarity threshold are returned, so the result
set is never padded with unrelated text."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import quota, usage
from app.core.config import get_settings
from app.kb.embeddings import (
    EmbeddingError,
    EmbeddingProvider,
    assert_column_dimensions,
    get_embedding_provider,
)
from app.kb.errors import KbError

DEFAULTS = {"topK": 5, "similarityThreshold": 0.3, "rerank": "none"}


@dataclass
class RetrievalParams:
    top_k: int = 5
    threshold: float = 0.3
    document_ids: list[uuid.UUID] | None = None
    filename: str | None = None
    rerank: str = "none"  # none | lexical

    @classmethod
    def resolve(cls, *layers: dict[str, Any] | None) -> "RetrievalParams":
        """Later layers override earlier ones: defaults < KB settings < agent config < call args."""
        merged: dict[str, Any] = dict(DEFAULTS)
        for layer in layers:
            for k, v in (layer or {}).items():
                if v is not None:
                    merged[k] = v
        s = get_settings()
        try:
            top_k = int(merged["topK"])
            threshold = float(merged["similarityThreshold"])
        except (TypeError, ValueError) as exc:
            raise KbError("invalid_retrieval_config", "topK / similarityThreshold must be numbers", 422) from exc
        if not 1 <= top_k <= s.kb_search_max_top_k:
            raise KbError("invalid_retrieval_config", f"topK must be between 1 and {s.kb_search_max_top_k}", 422)
        if not 0.0 <= threshold <= 1.0:
            raise KbError("invalid_retrieval_config", "similarityThreshold must be between 0 and 1", 422)
        rerank = merged.get("rerank", "none")
        if rerank not in {"none", "lexical"}:
            raise KbError("invalid_retrieval_config", "rerank must be 'none' or 'lexical'", 422)
        docs = merged.get("documentIds")
        return cls(top_k, threshold, [uuid.UUID(str(d)) for d in docs] if docs else None,
                   merged.get("filename"), rerank)


@dataclass
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    filename: str
    chunk_index: int
    content: str
    score: float
    page_start: int | None
    page_end: int | None
    section: str | None

    def page_label(self) -> str | None:
        if self.page_start is None:
            return None
        if self.page_end and self.page_end != self.page_start:
            return f"{self.page_start}-{self.page_end}"
        return str(self.page_start)


@dataclass
class RetrievalResult:
    results: list[RetrievedChunk]
    knowledge_base_ids: list[uuid.UUID] = field(default_factory=list)
    embedding_model: str | None = None


_TOKEN = re.compile(r"[a-z0-9]{3,}")


def _lexical_boost(query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
    q = set(_TOKEN.findall(query.lower()))
    if not q:
        return chunks
    for c in chunks:
        overlap = len(q & set(_TOKEN.findall(c.content.lower()))) / len(q)
        c.score = round(0.8 * c.score + 0.2 * overlap, 6)
    return sorted(chunks, key=lambda c: c.score, reverse=True)


async def authorized_knowledge_bases(
    db: AsyncSession, tenant_id: uuid.UUID, kb_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    """Ids that exist in this tenant AND are enabled (the caller decides what
    to do with the rest)."""
    if not kb_ids:
        return []
    stmt = text(
        "SELECT id FROM knowledge_bases WHERE tenant_id = :t AND enabled AND id = ANY(:ids)"
    ).bindparams(bindparam("ids", type_=ARRAY(PG_UUID(as_uuid=True))))
    return list((await db.execute(stmt, {"t": tenant_id, "ids": list(kb_ids)})).scalars())


def vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


async def retrieve(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    knowledge_base_ids: list[uuid.UUID],
    query: str,
    params: RetrievalParams,
    embedder: EmbeddingProvider | None = None,
) -> RetrievalResult:
    query = (query or "").strip()
    if not query:
        raise KbError("empty_query", "A search query is required", 422)
    if len(query) > 2000:
        raise KbError("query_too_long", "The query is too long (max 2000 characters)", 422)

    kbs = await authorized_knowledge_bases(db, tenant_id, knowledge_base_ids)
    if not kbs:
        return RetrievalResult([])

    provider = embedder or get_embedding_provider()
    await assert_column_dimensions(db)
    await quota.check_remaining(db, tenant_id, "embedding_tokens", 1)
    [qvec] = await provider.embed([query], is_query=True)
    reported = getattr(provider, "last_usage_tokens", None)
    await usage.record_usage(
        db, tenant_id, "embedding_tokens", reported if reported is not None else usage.estimate_tokens(query),
        key=f"embq:{uuid.uuid4()}", source="provider" if reported is not None else "estimated", unit="tokens",
        metadata={"purpose": "query", "model": provider.model},
        cost_usd=usage.embedding_cost_usd(reported if reported is not None else usage.estimate_tokens(query)))

    limit = params.top_k * (3 if params.rerank != "none" else 1)
    where = [
        "c.tenant_id = :tenant", "d.tenant_id = :tenant", "c.knowledge_base_id = ANY(:kbs)",
        "d.status = 'ready'", "c.embedding_model = :model",
        "(c.embedding <=> CAST(:q AS vector)) <= :maxdist",
    ]
    binds: dict[str, Any] = {
        "tenant": tenant_id, "kbs": kbs, "q": vector_literal(qvec), "model": provider.model,
        "maxdist": 1.0 - params.threshold, "limit": limit,
    }
    extra = []
    if params.document_ids:
        where.append("c.document_id = ANY(:docs)")
        binds["docs"] = params.document_ids
    if params.filename:
        where.append("d.filename = :fname")
        binds["fname"] = params.filename
    sql = (
        "SELECT c.id, c.document_id, c.knowledge_base_id, c.chunk_index, c.content, c.page_start, c.page_end, "
        "c.section, d.filename, 1 - (c.embedding <=> CAST(:q AS vector)) AS score "
        "FROM kb_chunks c JOIN kb_documents d ON d.id = c.document_id "
        "WHERE " + " AND ".join(where) + " ORDER BY c.embedding <=> CAST(:q AS vector) LIMIT :limit"
    )
    stmt = text(sql).bindparams(bindparam("kbs", type_=ARRAY(PG_UUID(as_uuid=True))))
    if params.document_ids:
        stmt = stmt.bindparams(bindparam("docs", type_=ARRAY(PG_UUID(as_uuid=True))))
    # filtered ANN: let the HNSW index keep scanning until enough rows match
    await db.execute(text("SET LOCAL hnsw.ef_search = 100"))
    await db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    rows = (await db.execute(stmt, binds)).all()
    chunks = [
        RetrievedChunk(r.id, r.document_id, r.knowledge_base_id, r.filename, r.chunk_index, r.content,
                       float(r.score), r.page_start, r.page_end, r.section)
        for r in rows
    ]
    chunks.sort(key=lambda c: c.score, reverse=True)
    if params.rerank == "lexical":
        chunks = _lexical_boost(query, chunks)
    del extra
    return RetrievalResult(chunks[: params.top_k], kbs, provider.model)


__all__ = ["RetrievalParams", "RetrievedChunk", "RetrievalResult", "retrieve", "authorized_knowledge_bases",
           "EmbeddingError"]
