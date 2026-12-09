"""Upload validation and safe text extraction.

Security posture: uploaded files are untrusted. Type is decided by extension
*and* content sniffing (declared MIME must agree), size/page/character limits
are enforced, ZIP-based formats are checked for decompression bombs before
parsing, nothing is executed, and parsing runs in a worker thread with a
timeout. Only text is kept (no macros, embedded objects or images)."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field

from app.core.config import get_settings
from app.kb.errors import KbError, ParseError

ALLOWED: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
    ".txt": {"text/plain"},
    ".md": {"text/markdown", "text/x-markdown", "text/plain"},
    ".markdown": {"text/markdown", "text/x-markdown", "text/plain"},
    ".csv": {"text/csv", "application/csv", "application/vnd.ms-excel", "text/plain"},
}
CANONICAL_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
}
GENERIC_MIME = {"application/octet-stream", "binary/octet-stream", ""}
SUPPORTED_EXTENSIONS = sorted(ALLOWED)


@dataclass
class Segment:
    text: str
    page: int | None = None
    section: str | None = None


@dataclass
class ParsedDocument:
    segments: list[Segment]
    page_count: int | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return sum(len(s.text) for s in self.segments)


def sanitize_filename(raw: str | None) -> str:
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    return name[:255]


def validate_upload(filename: str | None, content_type: str | None, data: bytes) -> tuple[str, str, str]:
    """Returns (clean_filename, extension, canonical_mime) or raises KbError."""
    settings = get_settings()
    name = sanitize_filename(filename)
    if not name or "." not in name:
        raise KbError("invalid_filename", "A filename with a supported extension is required", 422)
    ext = "." + name.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED:
        raise KbError(
            "unsupported_type",
            f"Unsupported file type '{ext}'. Supported: {', '.join(SUPPORTED_EXTENSIONS)}",
            415,
        )
    declared = (content_type or "").split(";")[0].strip().lower()
    if declared not in GENERIC_MIME and declared not in ALLOWED[ext]:
        raise KbError("mime_mismatch", f"Content type '{declared}' does not match a '{ext}' file", 415)
    if len(data) == 0:
        raise KbError("empty_file", "The file is empty", 422)
    if len(data) > settings.kb_max_file_bytes:
        raise KbError(
            "file_too_large", f"File exceeds the {settings.kb_max_file_bytes // (1024 * 1024)} MB limit", 413
        )
    _sniff(ext, data)
    return name, ext, CANONICAL_MIME[ext]


def _sniff(ext: str, data: bytes) -> None:
    if ext == ".pdf":
        if not data[:1024].lstrip().startswith(b"%PDF-"):
            raise KbError("content_mismatch", "File content is not a PDF", 415)
    elif ext == ".docx":
        _check_zip(data)
    else:
        if b"\x00" in data[:8192]:
            raise KbError("content_mismatch", "File content is binary, not text", 415)


def _check_zip(data: bytes) -> zipfile.ZipFile:
    if not data.startswith(b"PK\x03\x04"):
        raise KbError("content_mismatch", "File content is not a DOCX document", 415)
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except zipfile.BadZipFile as exc:
        raise KbError("malformed_document", "The DOCX file is corrupt", 422) from exc
    names = {i.filename for i in infos}
    if "word/document.xml" not in names or "[Content_Types].xml" not in names:
        raise KbError("content_mismatch", "File content is not a DOCX document", 415)
    total = sum(i.file_size for i in infos)
    if total > get_settings().kb_max_docx_uncompressed_bytes or len(infos) > 5000:
        raise KbError("archive_too_large", "The document expands to an unsafe size", 422)
    return zf


# ------------------------------------------------------------------ extractors


def extract(ext: str, data: bytes) -> ParsedDocument:
    try:
        if ext == ".pdf":
            doc = _extract_pdf(data)
        elif ext == ".docx":
            doc = _extract_docx(data)
        elif ext in {".md", ".markdown"}:
            doc = _extract_markdown(_decode(data))
        elif ext == ".csv":
            doc = _extract_csv(_decode(data))
        else:
            doc = ParsedDocument([Segment(t.strip()) for t in re.split(r"\n{2,}", _decode(data)) if t.strip()])
    except (ParseError, KbError):
        raise
    except Exception as exc:  # noqa: BLE001 - malformed input must never crash the worker
        raise ParseError("malformed_document", f"The document could not be parsed ({type(exc).__name__})") from exc
    if doc.char_count == 0:
        raise ParseError("empty_document", "No text could be extracted from the document")
    if doc.char_count > get_settings().kb_max_extracted_chars:
        raise ParseError("too_much_text", "The document contains more text than the configured limit")
    return doc


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    try:
        return data.decode("cp1252")  # common for legacy exports; never raises on text-like data
    except UnicodeDecodeError as exc:
        raise ParseError("encoding_error", "The text encoding could not be determined") from exc


def _extract_pdf(data: bytes) -> ParsedDocument:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    settings = get_settings()
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:  # noqa: BLE001
                ok = 0
            if not ok:
                raise ParseError("encrypted_pdf", "The PDF is password-protected")
        n = len(reader.pages)
    except ParseError:
        raise
    except (PdfReadError, ValueError, OSError, KeyError, TypeError) as exc:
        raise ParseError("malformed_document", "The PDF is corrupt or unreadable") from exc
    if n > settings.kb_max_pdf_pages:
        raise ParseError("too_many_pages", f"PDF has {n} pages; the limit is {settings.kb_max_pdf_pages}")
    segments: list[Segment] = []
    empty_pages = 0
    for i, page in enumerate(reader.pages, start=1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:  # noqa: BLE001
            text = ""
        if text:
            segments.append(Segment(text, page=i))
        else:
            empty_pages += 1
    if not segments:
        raise ParseError(
            "no_extractable_text",
            "No extractable text found. This looks like a scanned or image-only PDF; OCR is not "
            "supported in this deployment (see docs/knowledge-base-rag.md).",
        )
    warnings = [f"{empty_pages} page(s) had no extractable text (images/scans are not OCR'd)"] if empty_pages else []
    return ParsedDocument(segments, page_count=n, warnings=warnings)


def _extract_docx(data: bytes) -> ParsedDocument:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    _check_zip(data)
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise ParseError("malformed_document", "The DOCX file is corrupt or unreadable") from exc
    segments: list[Segment] = []
    section: str | None = None
    buf: list[str] = []

    def flush() -> None:
        if buf:
            segments.append(Segment("\n".join(buf), section=section))
            buf.clear()

    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style = (para.style.name if para.style is not None else "") or ""
            if style.lower().startswith("heading") or style.lower() == "title":
                flush()
                section = text[:200]
            buf.append(text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, doc)
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    buf.append(" | ".join(cells))
    flush()
    return ParsedDocument(segments)


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def _extract_markdown(text: str) -> ParsedDocument:
    segments: list[Segment] = []
    stack: list[tuple[int, str]] = []
    buf: list[str] = []
    in_fence = False

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            segments.append(Segment(body, section=" > ".join(t for _, t in stack) or None))
        buf.clear()

    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        m = None if in_fence else _MD_HEADING.match(line)
        if m:
            flush()
            level, title = len(m.group(1)), m.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title[:120]))
            buf.append(line)
        else:
            buf.append(line)
    flush()
    return ParsedDocument(segments)


def _extract_csv(text: str) -> ParsedDocument:
    csv.field_size_limit(1_000_000)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if i >= 200_000:
            raise ParseError("too_many_rows", "The CSV has more rows than the supported limit")
        if any(c.strip() for c in row):
            rows.append([c.strip() for c in row])
    if len(rows) < 1:
        return ParsedDocument([])
    header, body = rows[0], rows[1:]
    if not body:  # header-only: treat the single row as data
        header, body = [f"column {i + 1}" for i in range(len(rows[0]))], rows
    group = 20
    segments = []
    for start in range(0, len(body), group):
        lines = []
        for r in body[start:start + group]:
            lines.append("; ".join(f"{h or f'column {j + 1}'}: {v}" for j, (h, v) in enumerate(zip(header, r)) if v))
        segments.append(Segment("\n".join(lines), section=f"rows {start + 1}-{min(start + group, len(body))}"))
    return ParsedDocument(segments)
