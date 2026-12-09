import io
import zipfile

import pytest

from app.core.config import get_settings
from app.kb import parsing
from app.kb.chunking import ChunkConfig, chunk_segments, stable_chunk_id
from app.kb.errors import KbError, ParseError
from app.kb.parsing import Segment, extract, sanitize_filename, validate_upload

from tests.kb_helpers import make_docx, make_encrypted_pdf, make_pdf, make_scanned_pdf

# ------------------------------------------------------------ upload validation


def test_supported_types_accepted():
    for name, mime, data in [
        ("a.pdf", "application/pdf", make_pdf(["x"])), ("a.docx", None, make_docx([("p", "x")])),
        ("a.txt", "text/plain", b"hello"), ("a.md", "text/markdown", b"# t"), ("a.csv", "text/csv", b"a,b\n1,2"),
        ("a.csv", "application/octet-stream", b"a,b\n1,2"),
    ]:
        n, ext, canon = validate_upload(name, mime, data)
        assert n == name and ext == "." + name.split(".")[1] and canon


@pytest.mark.parametrize("name,mime,data,code", [
    ("evil.exe", "application/octet-stream", b"MZ", "unsupported_type"),
    ("noext", "text/plain", b"x", "invalid_filename"),
    ("a.pdf", "image/png", b"%PDF-1.4", "mime_mismatch"),
    ("a.txt", "application/pdf", b"x", "mime_mismatch"),
    ("a.pdf", "application/pdf", b"MZ not a pdf", "content_mismatch"),
    ("a.docx", None, b"plain text pretending", "content_mismatch"),
    ("a.txt", "text/plain", b"abc\x00\x01binary", "content_mismatch"),
    ("a.txt", "text/plain", b"", "empty_file"),
])
def test_rejected_uploads(name, mime, data, code):
    with pytest.raises(KbError) as e:
        validate_upload(name, mime, data)
    assert e.value.code == code


def test_size_limit(monkeypatch):
    monkeypatch.setattr(get_settings(), "kb_max_file_bytes", 100)
    with pytest.raises(KbError) as e:
        validate_upload("a.txt", "text/plain", b"x" * 101)
    assert e.value.code == "file_too_large" and e.value.status_code == 413


def test_filename_sanitised_against_traversal_and_control_chars():
    assert sanitize_filename("../../etc/passwd.txt") == "passwd.txt"
    assert sanitize_filename("C:\\dir\\file.md") == "file.md"
    assert sanitize_filename("a\x00b\r\n.txt") == "ab.txt"
    assert len(sanitize_filename("x" * 400 + ".txt")) <= 255


def test_zip_bomb_and_fake_docx_rejected(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("word/document.xml", "<x/>" + "A" * 5_000_000)
    monkeypatch.setattr(get_settings(), "kb_max_docx_uncompressed_bytes", 1_000_000)
    with pytest.raises(KbError) as e:
        validate_upload("bomb.docx", None, buf.getvalue())
    assert e.value.code == "archive_too_large"
    plain = io.BytesIO()
    with zipfile.ZipFile(plain, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(KbError) as e:
        validate_upload("x.docx", None, plain.getvalue())
    assert e.value.code == "content_mismatch"


# ------------------------------------------------------------------ extraction


def test_pdf_text_with_page_numbers():
    doc = extract(".pdf", make_pdf(["Refund policy applies within 30 days", "Shipping takes five days"]))
    assert doc.page_count == 2
    assert [(s.page, "Refund" in s.text) for s in doc.segments] == [(1, True), (2, False)]


def test_scanned_pdf_reports_ocr_limitation():
    with pytest.raises(ParseError) as e:
        extract(".pdf", make_scanned_pdf())
    assert e.value.code == "no_extractable_text" and "OCR" in e.value.message


def test_encrypted_and_malformed_pdf():
    with pytest.raises(ParseError) as e:
        extract(".pdf", make_encrypted_pdf())
    assert e.value.code == "encrypted_pdf"
    for junk in (b"%PDF-1.4 this is garbage", b"%PDF-" + b"\xff" * 200):
        with pytest.raises(ParseError) as e:
            extract(".pdf", junk)
        assert e.value.code in {"malformed_document", "no_extractable_text"}


def test_pdf_page_limit(monkeypatch):
    monkeypatch.setattr(get_settings(), "kb_max_pdf_pages", 2)
    with pytest.raises(ParseError) as e:
        extract(".pdf", make_pdf(["a", "b", "c"]))
    assert e.value.code == "too_many_pages"


def test_docx_headings_become_sections_and_tables_are_read():
    data = make_docx([("h1", "Refunds"), ("p", "Refunds take 5 days."), ("h1", "Shipping"), ("p", "Ships in 2 days.")],
                     table=[["Plan", "Price"], ["Pro", "20"]])
    doc = extract(".docx", data)
    sections = [s.section for s in doc.segments]
    assert "Refunds" in sections and "Shipping" in sections
    assert any("Pro | 20" in s.text for s in doc.segments)


def test_corrupt_docx():
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("word/document.xml", "<not-closed")
    with pytest.raises(ParseError) as e:
        extract(".docx", bad.getvalue())
    assert e.value.code == "malformed_document"


def test_text_markdown_csv():
    assert extract(".txt", "Hello\n\nWorld".encode()).segments[1].text == "World"
    assert extract(".txt", "caf\u00e9".encode("cp1252")).segments[0].text == "caf\u00e9"
    md = extract(".md", b"# Title\nintro\n## Sub\nbody text\n```\n# not a heading\n```\n")
    assert [s.section for s in md.segments] == ["Title", "Title > Sub"]
    assert "# not a heading" in md.segments[1].text
    csv_doc = extract(".csv", b"name,price\nWidget,10\nGadget,20\n")
    assert "name: Widget; price: 10" in csv_doc.segments[0].text and csv_doc.segments[0].section == "rows 1-2"


def test_empty_documents_are_reported():
    for ext, data in [(".txt", b"   \n\n  "), (".csv", b"\n\n"), (".md", b"\n")]:
        with pytest.raises(ParseError) as e:
            extract(ext, data)
        assert e.value.code == "empty_document"


# -------------------------------------------------------------------- chunking


def _segs():
    return [Segment("Alpha beta gamma. " * 40, page=1), Segment("Delta epsilon zeta. " * 40, page=2),
            Segment("Refund text here. " * 30, page=3, section="Refunds")]


def test_chunks_respect_size_overlap_and_metadata():
    cs = chunk_segments(_segs(), ChunkConfig(size=300, overlap=60))
    assert all(len(c.text) <= 300 for c in cs)
    assert [c.index for c in cs] == list(range(len(cs)))
    assert all(c.page_start == c.page_end for c in cs)  # pages are citation units: chunks never span pages
    assert {c.page_start for c in cs} == {1, 2, 3}
    assert all(c.section == "Refunds" for c in cs if c.page_start == 3)
    assert all(c.section is None for c in cs if c.page_end in (1, 2))  # never crosses a section
    # overlap: a chunk starts with text from the end of the previous one
    same = [c for c in cs if c.page_start == 1]
    assert any(b.text.split("\n")[0] in a.text for a, b in zip(same, same[1:]))


def test_chunking_prefers_natural_boundaries():
    text = "First sentence is here. Second sentence is here. Third sentence is here. " * 8
    cs = chunk_segments([Segment(text)], ChunkConfig(size=200, overlap=0))
    assert all(c.text.rstrip().endswith(".") for c in cs)  # no mid-sentence cuts when sentences fit


def test_unbroken_text_is_still_split():
    cs = chunk_segments([Segment("x" * 1000)], ChunkConfig(size=300, overlap=0))
    assert len(cs) == 4 and all(len(c.text) <= 300 for c in cs)


def test_stable_chunk_ids_and_hashes():
    import uuid

    doc = uuid.uuid4()
    a = chunk_segments(_segs(), ChunkConfig(size=300, overlap=60))
    b = chunk_segments(_segs(), ChunkConfig(size=300, overlap=60))
    assert [stable_chunk_id(doc, "recursive", c) for c in a] == [stable_chunk_id(doc, "recursive", c) for c in b]
    assert len({stable_chunk_id(doc, "recursive", c) for c in a}) == len(a)
    assert stable_chunk_id(doc, "recursive", a[0]) != stable_chunk_id(uuid.uuid4(), "recursive", a[0])


def test_strategies_and_config_validation():
    assert chunk_segments(_segs(), ChunkConfig(strategy="fixed", size=300, overlap=50))
    for bad in (ChunkConfig(strategy="nope"), ChunkConfig(size=50), ChunkConfig(size=500, overlap=300)):
        with pytest.raises(KbError):
            chunk_segments(_segs(), bad)
    assert parsing.SUPPORTED_EXTENSIONS == [".csv", ".docx", ".markdown", ".md", ".pdf", ".txt"]
