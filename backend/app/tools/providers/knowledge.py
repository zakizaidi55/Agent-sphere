"""`knowledge.search` — retrieval over the knowledge bases explicitly assigned
to the calling agent. The model cannot choose knowledge bases: the list comes
from the agent version (server side) via `ctx.settings`, and every id is
re-authorised against the tenant (and `enabled`) at execution time."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text

from app.kb.citations import format_results
from app.kb.embeddings import EmbeddingError, get_embedding_provider
from app.kb.errors import KbError
from app.kb.retrieval import RetrievalParams, authorized_knowledge_bases, retrieve
from app.tools.base import ToolContext, ToolError, ToolSpec
from app.tools.registry import register_tool

MAX_RESULTS = 8
NO_RESULTS_NOTE = (
    "No sufficiently relevant passages were found in the assigned knowledge bases. "
    "Tell the user the knowledge base does not contain this information; do not invent an answer."
)


class _MemoEmbedder:
    """Embeds the query once even when several knowledge bases are searched."""

    def __init__(self, inner):
        self._inner, self._cache = inner, {}
        self.name, self.model, self.dimensions = inner.name, inner.model, inner.dimensions

    async def embed(self, texts, *, is_query: bool = False):
        key = (tuple(texts), is_query)
        if key not in self._cache:
            self._cache[key] = await self._inner.embed(texts, is_query=is_query)
        return self._cache[key]


async def _source_offset(ctx: ToolContext) -> int:
    ae = ctx.correlation.get("agent_execution_id")
    if not ae or ctx.db is None:
        return 0
    row = (await ctx.db.execute(text(
        "SELECT COALESCE(SUM((output_meta->'counts'->>'results')::int), 0) FROM tool_executions "
        "WHERE tenant_id = :t AND agent_execution_id = :a AND tool_key = 'knowledge.search' AND status = 'succeeded'"
    ), {"t": ctx.tenant_id, "a": uuid.UUID(ae)})).scalar_one()
    return int(row)


async def handler(args: dict[str, Any], ctx: ToolContext) -> Any:
    assigned = ctx.settings.get("knowledgeBases") or []
    if ctx.db is None or not assigned:
        raise ToolError("no_knowledge_base", "No knowledge base is assigned to this agent")
    try:
        ids = [uuid.UUID(str(a["id"])) for a in assigned]
        allowed = set(await authorized_knowledge_bases(ctx.db, ctx.tenant_id, ids))
        if not allowed:
            raise ToolError("knowledge_base_unavailable", "The assigned knowledge bases are disabled or no longer exist")
        embedder = _MemoEmbedder(get_embedding_provider())
        merged = []
        final_k = int(args.get("topK") or 0)
        for entry in assigned:
            kb_id = uuid.UUID(str(entry["id"]))
            if kb_id not in allowed:
                continue
            kb_settings = (await ctx.db.execute(text(
                "SELECT retrieval_settings FROM knowledge_bases WHERE id = :i AND tenant_id = :t"
            ), {"i": kb_id, "t": ctx.tenant_id})).scalar_one()
            params = RetrievalParams.resolve(
                kb_settings, entry.get("config"),
                {"documentIds": args.get("documentIds")},
            )
            final_k = final_k or params.top_k
            res = await retrieve(ctx.db, tenant_id=ctx.tenant_id, knowledge_base_ids=[kb_id],
                                 query=args["query"], params=params, embedder=embedder)
            merged.extend(res.results)
        merged.sort(key=lambda c: c.score, reverse=True)
        merged = merged[: min(final_k or MAX_RESULTS, MAX_RESULTS)]
        results = format_results(merged, offset=await _source_offset(ctx))
    except ToolError:
        raise
    except KbError as exc:
        raise ToolError(exc.code, exc.message) from exc
    except EmbeddingError as exc:
        raise ToolError(f"embedding_{exc.code}", f"Knowledge search is unavailable: {exc}", retryable=exc.retryable) from exc
    out: dict[str, Any] = {"results": results, "searched": len(allowed)}
    if not results:
        out["note"] = NO_RESULTS_NOTE
    return out


def _unavailable() -> str | None:
    try:
        get_embedding_provider()
    except EmbeddingError as exc:
        return str(exc)
    return None


register_tool(ToolSpec(
    key="knowledge.search", name="Search knowledge base", category="knowledge", version="1.0.0",
    description="Search the knowledge bases assigned to this agent and return relevant passages with source "
    "citations ([S1], [S2], …). Use it before answering questions that company documents might answer.",
    input_schema={"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 1000},
        "topK": {"type": "integer", "minimum": 1, "maximum": MAX_RESULTS},
        "documentIds": {"type": "array", "items": {"type": "string", "format": "uuid"}, "maxItems": 20}}},
    output_schema={"type": "object", "required": ["results"]},
    required_permissions=("knowledge:read",), timeout_seconds=30, handler=handler,
    unavailable_reason=_unavailable,
    docs="Assigned automatically to agents that have knowledge bases; it cannot be enabled manually. "
    "Only chunks above the similarity threshold are returned (an empty list is a valid, honest answer).",
))
