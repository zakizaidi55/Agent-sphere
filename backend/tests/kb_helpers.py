from __future__ import annotations

import hashlib
import io
import math
import re
import uuid
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.kb.embeddings import set_embedding_provider
from app.kb.ingestion import process_document
from app.models.knowledge import KbDocument

BASE = "/api/v1"
STOP = {"the", "and", "for", "are", "with", "that", "this", "from", "have", "has", "was", "were", "will", "what",
        "how", "you", "your", "can", "does", "our", "its", "but", "not", "all"}
_TOKEN = re.compile(r"[a-z0-9]{3,}")


class HashEmbedder:
    """Deterministic bag-of-words embedder: shared words => higher cosine
    similarity, so ranking/threshold tests are meaningful without a network."""

    name = "hash-test"
    model = "hash-embed-test"

    def __init__(self, dimensions: int = 768):
        self.dimensions = dimensions
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str], *, is_query: bool = False) -> list[list[float]]:
        self.calls.append(list(texts))
        out = []
        for t in texts:
            v = [0.0] * self.dimensions
            for tok in _TOKEN.findall(t.lower()):
                if tok in STOP:
                    continue
                h = int(hashlib.sha256(tok.encode()).hexdigest(), 16)
                v[h % self.dimensions] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


def install_embedder() -> HashEmbedder:
    e = HashEmbedder()
    set_embedding_provider(e)
    return e


def make_pdf(pages: list[str]) -> bytes:
    """A real, minimal text PDF (one text line per page)."""
    objs: list[bytes] = []
    n_pages = len(pages)
    kids = " ".join(f"{3 + i * 2} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    font_id = 3 + n_pages * 2
    for i, text in enumerate(pages):
        content_id = 4 + i * 2
        esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode())
        stream = f"BT /F1 12 Tf 72 720 Td ({esc}) Tj ET".encode()
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_scanned_pdf(pages: int = 2) -> bytes:
    from pypdf import PdfWriter

    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def make_encrypted_pdf() -> bytes:
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf(["secret"]))))
    w.encrypt("pw")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def make_docx(items: list[tuple[str, str]], table: list[list[str]] | None = None) -> bytes:
    """items: ("h1"|"p", text)."""
    from docx import Document

    d = Document()
    for kind, text in items:
        if kind == "h1":
            d.add_heading(text, level=1)
        else:
            d.add_paragraph(text)
    if table:
        t = d.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, val in enumerate(row):
                t.cell(r, c).text = val
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


async def upload(client, kb_id, filename: str, data: bytes, content_type: str = "text/plain"):
    with patch("app.kb.service.enqueue", new=AsyncMock(return_value=True)):
        return await client.post(f"{BASE}/knowledge-bases/{kb_id}/documents",
                                 files={"file": (filename, data, content_type)})


async def create_kb(client, name: str | None = None, **settings):
    r = await client.post(f"{BASE}/knowledge-bases", json={
        "name": name or f"KB {uuid.uuid4().hex[:6]}", "retrievalSettings": settings})
    assert r.status_code == 201, r.text
    return r.json()


async def ingest(db_session, doc_id: str, tenant_id=None):
    async with db_session() as s:
        d = (await s.execute(select(KbDocument).where(KbDocument.id == uuid.UUID(doc_id)))).scalar_one()
        tenant_id, rev = d.tenant_id, d.revision
    return await process_document(uuid.UUID(doc_id), tenant_id, rev, session_factory=db_session)


async def upload_and_ingest(client, db_session, kb_id, filename, data, content_type="text/plain"):
    r = await upload(client, kb_id, filename, data, content_type)
    assert r.status_code == 202, r.text
    doc = r.json()
    result = await ingest(db_session, doc["id"])
    return doc, result
