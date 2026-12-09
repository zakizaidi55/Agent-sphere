"""Configurable chunking. Strategies are registered by name so they can be
improved or replaced later without touching ingestion.

`recursive` (default): splits on paragraph > line > sentence > word boundaries,
packs units up to `size` characters, never crosses a section or page boundary (so a
citation's page number is exact), carries page references (page_start/page_end) and starts
each following chunk with up to `overlap` characters of the previous one so
context is not cut mid-thought. `fixed` is a simple character window."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from app.kb.errors import KbError
from app.kb.parsing import Segment

CHUNK_NAMESPACE = uuid.UUID("6f1c2a6e-3c1b-4b0e-9a55-0d8d9b6f4a11")


@dataclass(frozen=True)
class ChunkConfig:
    strategy: str = "recursive"
    size: int = 1000
    overlap: int = 150

    def validate(self) -> "ChunkConfig":
        if self.strategy not in STRATEGIES:
            raise KbError("invalid_chunk_config", f"Unknown chunk strategy '{self.strategy}'", 422)
        if not 200 <= self.size <= 4000:
            raise KbError("invalid_chunk_config", "chunkSize must be between 200 and 4000", 422)
        if not 0 <= self.overlap <= self.size // 2:
            raise KbError("invalid_chunk_config", "chunkOverlap must be between 0 and half of chunkSize", 422)
        return self


@dataclass
class ChunkDraft:
    index: int
    text: str
    page_start: int | None
    page_end: int | None
    section: str | None

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])")


def _split_units(text: str, size: int) -> list[str]:
    """Break text into pieces <= size along the most natural boundaries."""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    for splitter in (
        lambda t: re.split(r"\n{2,}", t),
        lambda t: t.split("\n"),
        lambda t: _SENTENCE.split(t),
        lambda t: re.split(r"(?<=[;,])\s+", t),
        lambda t: t.split(" "),
    ):
        parts = [p for p in splitter(text) if p.strip()]
        if len(parts) > 1:
            out: list[str] = []
            for p in parts:
                out.extend(_split_units(p, size))
            return out
    return [text[i:i + size] for i in range(0, len(text), size)]  # unbroken string


@dataclass
class _Unit:
    text: str
    page: int | None
    section: str | None


def _recursive(segments: list[Segment], cfg: ChunkConfig) -> list[ChunkDraft]:
    units: list[_Unit] = []
    for seg in segments:
        units.extend(_Unit(t, seg.page, seg.section) for t in _split_units(seg.text, cfg.size))

    chunks: list[ChunkDraft] = []
    cur: list[_Unit] = []

    def length(us: list[_Unit]) -> int:
        return sum(len(u.text) for u in us) + max(len(us) - 1, 0)

    def flush() -> None:
        if not cur:
            return
        pages = [u.page for u in cur if u.page is not None]
        chunks.append(ChunkDraft(
            index=len(chunks), text="\n".join(u.text for u in cur),
            page_start=min(pages) if pages else None, page_end=max(pages) if pages else None,
            section=cur[0].section,
        ))

    for unit in units:
        if cur and (unit.section != cur[-1].section or (
                unit.page is not None and cur[-1].page is not None and unit.page != cur[-1].page)):
            flush()
            cur = []  # never overlap across sections / pages
        if cur and length(cur) + 1 + len(unit.text) > cfg.size:
            flush()
            carry: list[_Unit] = []
            total = 0
            for u in reversed(cur):  # overlap: trailing whole units up to `overlap` chars
                if total + len(u.text) > cfg.overlap:
                    break
                carry.insert(0, u)
                total += len(u.text) + 1
            cur = carry
            if cur and length(cur) + 1 + len(unit.text) > cfg.size:
                cur = []
        cur.append(unit)
    flush()
    return chunks


def _fixed(segments: list[Segment], cfg: ChunkConfig) -> list[ChunkDraft]:
    chunks: list[ChunkDraft] = []
    step = max(cfg.size - cfg.overlap, 1)
    for seg in segments:
        t = seg.text.strip()
        for i in range(0, len(t), step):
            piece = t[i:i + cfg.size].strip()
            if piece:
                chunks.append(ChunkDraft(len(chunks), piece, seg.page, seg.page, seg.section))
            if i + cfg.size >= len(t):
                break
    return chunks


STRATEGIES: dict[str, Callable[[list[Segment], ChunkConfig], list[ChunkDraft]]] = {
    "recursive": _recursive,
    "fixed": _fixed,
}


def chunk_segments(segments: list[Segment], cfg: ChunkConfig) -> list[ChunkDraft]:
    cfg.validate()
    chunks = STRATEGIES[cfg.strategy](segments, cfg)
    for i, c in enumerate(chunks):
        c.index = i
    return chunks


def stable_chunk_id(document_id: uuid.UUID, strategy: str, draft: ChunkDraft) -> uuid.UUID:
    return uuid.uuid5(CHUNK_NAMESPACE, f"{document_id}:{strategy}:{draft.index}:{draft.content_hash[:16]}")
