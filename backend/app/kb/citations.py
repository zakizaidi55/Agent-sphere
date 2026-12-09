"""Source attribution. Citations are derived from what was actually
retrieved, never from model text; model-written markers that do not map to a
retrieved chunk are reported as unverified and dropped."""

from __future__ import annotations

import re
from typing import Any

from app.kb.retrieval import RetrievedChunk

MAX_CHUNK_CHARS = 900
_MARKER = re.compile(r"\[(S\d+)\]")


def format_results(chunks: list[RetrievedChunk], offset: int = 0) -> list[dict[str, Any]]:
    out = []
    for i, c in enumerate(chunks, start=1):
        out.append({
            "citation": f"S{offset + i}",
            "chunkId": str(c.chunk_id),
            "documentId": str(c.document_id),
            "knowledgeBaseId": str(c.knowledge_base_id),
            "filename": c.filename,
            "page": c.page_label(),
            "section": c.section,
            "score": round(c.score, 4),
            "text": c.content[:MAX_CHUNK_CHARS],
        })
    return out


def build_citations(answer: str, retrieved: list[dict[str, Any]]) -> dict[str, Any]:
    """`retrieved` = every result object returned to the model in this run."""
    by_marker = {r["citation"]: r for r in retrieved}
    used_markers = list(dict.fromkeys(_MARKER.findall(answer or "")))
    verified = [by_marker[m] for m in used_markers if m in by_marker]
    unverified = [m for m in used_markers if m not in by_marker]
    strip = lambda r: {k: v for k, v in r.items() if k != "text"}  # noqa: E731
    return {
        "citations": [strip(r) for r in verified],
        "unverifiedCitations": unverified,
        "retrievedSources": [strip(r) for r in retrieved],
        "grounded": bool(verified),
    }
