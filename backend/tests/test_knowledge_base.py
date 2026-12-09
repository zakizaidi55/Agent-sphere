"""Knowledge bases: management, upload, async ingestion, retrieval, isolation."""

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import event, func, select, text

from app.core.config import get_settings
from app.kb import embeddings as emb
from app.kb.embeddings import EmbeddingError, set_embedding_provider
from app.kb.ingestion import process_document
from app.kb.retrieval import RetrievalParams, retrieve
from app.models.agent import AgentKnowledgeBase
from app.models.identity import Tenant
from app.models.knowledge import KbChunk, KbDocument, KbDocumentBlob, KnowledgeBase

from tests.approval_helpers import add_member
from tests.kb_helpers import (
    BASE, create_kb, ingest, install_embedder, make_pdf, make_scanned_pdf, upload, upload_and_ingest,
)

pytestmark = pytest.mark.asyncio

REFUND = b"Refund policy. Customers may request a refund within 30 days of purchase. Refunds are paid to the original payment method."
SHIPPING = b"Shipping policy. Standard shipping takes five business days. Express shipping takes two business days."
HOLIDAY = b"Holiday schedule. The office is closed on public holidays and the winter break."


@pytest.fixture(autouse=True)
def embedder():
    emb._column_dims = None
    e = install_embedder()
    yield e
    set_embedding_provider(None)


async def count(db_session, model, **where):
    async with db_session() as s:
        stmt = select(func.count()).select_from(model)
        for k, v in where.items():
            stmt = stmt.where(getattr(model, k) == v)
        return (await s.execute(stmt)).scalar_one()


async def tenant_a(db_session):
    async with db_session() as s:
        return (await s.execute(select(Tenant.id).where(Tenant.slug == "tenant-a"))).scalar_one()


# ------------------------------------------------------------------ management


async def test_kb_crud_stats_settings_and_enable_disable(client):
    kb = await create_kb(client, "Policies", topK=4, similarityThreshold=0.4, chunkSize=800)
    assert kb["status"] == "empty" and kb["documentCount"] == 0 and kb["storageBytes"] == 0 and kb["enabled"]
    assert kb["retrievalSettings"]["topK"] == 4
    assert (await client.post(f"{BASE}/knowledge-bases", json={"name": "Policies"})).status_code == 409
    for bad in ({"topK": 0}, {"similarityThreshold": 1.5}, {"chunkSize": 50}, {"chunkOverlap": 900}, {"bogus": 1}, {"rerank": "x"}):
        r = await client.post(f"{BASE}/knowledge-bases", json={"name": f"bad{uuid.uuid4().hex[:4]}", "retrievalSettings": bad})
        assert r.status_code == 422, bad
    r = await client.patch(f"{BASE}/knowledge-bases/{kb['id']}", json={"description": "d", "enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["description"] == "d"
    assert len((await client.get(f"{BASE}/knowledge-bases")).json()["items"]) == 1
    assert (await client.get(f"{BASE}/knowledge-bases/{kb['id']}")).json()["assignedAgents"] == []
    assert (await client.delete(f"{BASE}/knowledge-bases/{kb['id']}")).status_code == 204
    assert (await client.get(f"{BASE}/knowledge-bases/{kb['id']}")).status_code == 404


async def test_changing_chunk_settings_recommends_reprocess(client, db_session):
    kb = await create_kb(client)
    await upload_and_ingest(client, db_session, kb["id"], "a.txt", REFUND)
    r = await client.patch(f"{BASE}/knowledge-bases/{kb['id']}", json={"retrievalSettings": {"chunkSize": 500}})
    assert r.json()["reprocessRecommended"] is True
    r = await client.patch(f"{BASE}/knowledge-bases/{kb['id']}", json={"retrievalSettings": {"chunkSize": 500, "topK": 3}})
    assert r.json()["reprocessRecommended"] is False


async def test_rbac_for_knowledge_endpoints(client, db_session, as_tenant):
    kb = await create_kb(client)
    tid = await tenant_a(db_session)
    viewer, vrole = await add_member(db_session, tid, "viewer", "v@kb.example")
    member, mrole = await add_member(db_session, tid, "member", "m@kb.example")
    as_tenant(tid, viewer, vrole)
    assert (await client.get(f"{BASE}/knowledge-bases")).status_code == 200
    assert (await client.post(f"{BASE}/knowledge-bases", json={"name": "x"})).status_code == 403
    assert (await upload(client, kb["id"], "a.txt", REFUND)).status_code == 403
    assert (await client.delete(f"{BASE}/knowledge-bases/{kb['id']}")).status_code == 403
    as_tenant(tid, member, mrole)
    assert (await upload(client, kb["id"], "a.txt", REFUND)).status_code == 202
    assert (await client.delete(f"{BASE}/knowledge-bases/{kb['id']}")).status_code == 403  # members can't delete KBs


# -------------------------------------------------------------- upload validation


async def test_upload_validation_via_api(client, monkeypatch):
    kb = await create_kb(client)
    cases = [
        ("evil.exe", b"MZ", "application/octet-stream", 415),
        ("a.pdf", b"not a pdf", "application/pdf", 415),
        ("a.txt", b"x", "image/png", 415),
        ("a.txt", b"", "text/plain", 422),
    ]
    for name, data, mime, code in cases:
        r = await upload(client, kb["id"], name, data, mime)
        assert r.status_code == code, (name, r.text)
    monkeypatch.setattr(get_settings(), "kb_max_file_bytes", 50)
    assert (await upload(client, kb["id"], "big.txt", b"x" * 500)).status_code == 413
    monkeypatch.setattr(get_settings(), "kb_max_file_bytes", 10_000_000)
    ok = await upload(client, kb["id"], "../../sneaky/name.txt", REFUND)
    assert ok.status_code == 202 and ok.json()["filename"] == "name.txt"  # path stripped


async def test_duplicate_upload_detected_and_quotas(client, monkeypatch):
    kb = await create_kb(client)
    first = (await upload(client, kb["id"], "a.txt", REFUND)).json()
    dup = await upload(client, kb["id"], "renamed.txt", REFUND)
    assert dup.status_code == 409 and dup.json()["detail"]["documentId"] == first["id"]
    other = await create_kb(client)
    assert (await upload(client, other["id"], "a.txt", REFUND)).status_code == 202  # per-KB uniqueness
    monkeypatch.setattr(get_settings(), "kb_max_documents_per_kb", 1)
    assert (await upload(client, kb["id"], "b.txt", SHIPPING)).status_code == 409
    monkeypatch.setattr(get_settings(), "kb_max_documents_per_kb", 500)
    monkeypatch.setattr(get_settings(), "kb_max_storage_bytes_per_tenant", 10)
    assert (await upload(client, kb["id"], "c.txt", HOLIDAY)).status_code == 413


# -------------------------------------------------------------------- ingestion


async def test_upload_is_asynchronous_and_enqueues_a_job(client, db_session, embedder):
    kb = await create_kb(client)
    with patch("app.kb.service.enqueue", new=AsyncMock(return_value=True)) as enq:
        r = await client.post(f"{BASE}/knowledge-bases/{kb['id']}/documents",
                              files={"file": ("a.txt", REFUND, "text/plain")})
    assert r.status_code == 202 and r.json()["status"] == "pending"
    enq.assert_awaited_once()
    assert embedder.calls == [] and await count(db_session, KbChunk) == 0  # nothing processed in the request
    assert (await client.get(f"{BASE}/knowledge-bases/{kb['id']}")).json()["status"] == "processing"


async def test_processing_stores_chunks_vectors_and_metadata(client, db_session):
    kb = await create_kb(client, chunkSize=300, chunkOverlap=50)
    pdf = make_pdf(["Refund policy: customers can request a refund within 30 days.", "Shipping: five business days."])
    doc, res = await upload_and_ingest(client, db_session, kb["id"], "policy.pdf", pdf, "application/pdf")
    assert res["outcome"] == "ready"
    d = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents/{doc['id']}")).json()
    assert d["status"] == "ready" and d["pageCount"] == 2 and d["chunkCount"] >= 2 and d["embeddingModel"] == "hash-embed-test"
    chunks = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents/{doc['id']}/chunks")).json()
    assert chunks["total"] == d["chunkCount"] and {c["pageStart"] for c in chunks["items"]} == {1, 2}
    async with db_session() as s:
        dims = (await s.execute(text("SELECT vector_dims(embedding) FROM kb_chunks LIMIT 1"))).scalar_one()
        row = (await s.execute(select(KbChunk).limit(1))).scalar_one()
        assert dims == 768 and row.tenant_id and row.knowledge_base_id == uuid.UUID(kb["id"])
        assert row.chunk_metadata["filename"] == "policy.pdf" and row.document_id == uuid.UUID(doc["id"])
    stats = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}")).json()
    assert stats["status"] == "ready" and stats["documentCount"] == 1 and stats["chunkCount"] == d["chunkCount"]
    assert stats["storageBytes"] == len(pdf)


async def test_unprocessable_documents_fail_with_clear_errors(client, db_session):
    kb = await create_kb(client)
    scanned, r1 = await upload_and_ingest(client, db_session, kb["id"], "scan.pdf", make_scanned_pdf(), "application/pdf")
    blank, r2 = await upload_and_ingest(client, db_session, kb["id"], "blank.txt", b"   \n\n   ")
    broken, r3 = await upload_and_ingest(client, db_session, kb["id"], "broken.pdf", b"%PDF-1.4 garbage", "application/pdf")
    assert r1["outcome"] == r2["outcome"] == r3["outcome"] == "failed"
    docs = {d["filename"]: d for d in (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents")).json()["items"]}
    assert docs["scan.pdf"]["errorCode"] == "no_extractable_text" and "OCR" in docs["scan.pdf"]["errorMessage"]
    assert docs["blank.txt"]["errorCode"] == "empty_document"
    assert docs["broken.pdf"]["status"] == "failed" and docs["broken.pdf"]["errorMessage"]
    assert await count(db_session, KbChunk) == 0
    assert (await client.get(f"{BASE}/knowledge-bases/{kb['id']}")).json()["status"] == "error"


async def test_ingestion_is_idempotent_and_ignores_stale_jobs(client, db_session):
    kb = await create_kb(client)
    r = (await upload(client, kb["id"], "a.txt", REFUND)).json()
    results = await asyncio.gather(ingest(db_session, r["id"]), ingest(db_session, r["id"]), ingest(db_session, r["id"]))
    assert sorted(x["outcome"] for x in results).count("ready") == 1  # exactly one worker did the work
    assert await count(db_session, KbChunk) == (await client.get(
        f"{BASE}/knowledge-bases/{kb['id']}/documents/{r['id']}")).json()["chunkCount"]
    assert (await ingest(db_session, r["id"]))["outcome"] == "skipped"
    tid = await tenant_a(db_session)
    assert (await process_document(uuid.UUID(r["id"]), tid, 99, session_factory=db_session))["outcome"] in {"stale", "skipped"}
    assert (await process_document(uuid.uuid4(), tid, 1, session_factory=db_session))["outcome"] == "missing_or_locked"


async def test_reprocess_keeps_chunk_ids_and_replaces_rows(client, db_session):
    kb = await create_kb(client)
    doc, _ = await upload_and_ingest(client, db_session, kb["id"], "a.txt", REFUND)
    async with db_session() as s:
        before = set((await s.execute(select(KbChunk.id))).scalars())
    with patch("app.kb.service.enqueue", new=AsyncMock(return_value=True)) as enq:
        r = await client.post(f"{BASE}/knowledge-bases/{kb['id']}/documents/{doc['id']}/reprocess")
    assert r.status_code == 202 and r.json()["status"] == "pending"
    enq.assert_awaited_once()
    assert (await ingest(db_session, doc["id"]))["outcome"] == "ready"
    async with db_session() as s:
        after = set((await s.execute(select(KbChunk.id))).scalars())
    assert before == after  # stable chunk identifiers
    # a job for the previous revision is a no-op
    tid = await tenant_a(db_session)
    assert (await process_document(uuid.UUID(doc["id"]), tid, 1, session_factory=db_session))["outcome"] == "stale"


async def test_embeddings_are_reused_for_identical_text(client, db_session, embedder):
    kb1, kb2 = await create_kb(client), await create_kb(client)
    await upload_and_ingest(client, db_session, kb1["id"], "a.txt", REFUND)
    n = len(embedder.calls)
    await upload_and_ingest(client, db_session, kb2["id"], "a.txt", REFUND)
    assert len(embedder.calls) == n  # no new provider call: vector reused


async def test_embedding_failures_retry_or_fail_cleanly(client, db_session, embedder):
    kb = await create_kb(client)
    r = (await upload(client, kb["id"], "a.txt", REFUND)).json()

    async def transient(texts, **kw):
        raise EmbeddingError("rate limited", retryable=True, code="rate_limited")

    embedder.embed = transient
    res = await ingest(db_session, r["id"])
    assert res["outcome"] == "retry" and res["retry_in"] > 0
    d = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents/{r['id']}")).json()
    assert d["status"] == "pending" and d["attempts"] == 1

    async def permanent(texts, **kw):
        raise EmbeddingError("bad key", code="provider_auth")

    embedder.embed = permanent
    res = await ingest(db_session, r["id"])
    assert res["outcome"] == "failed"
    d = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents/{r['id']}")).json()
    assert d["status"] == "failed" and d["errorCode"] == "provider_auth" and await count(db_session, KbChunk) == 0


async def test_unconfigured_provider_fails_the_document_not_the_worker(client, db_session, monkeypatch):
    kb = await create_kb(client)
    r = (await upload(client, kb["id"], "a.txt", REFUND)).json()
    set_embedding_provider(None)
    monkeypatch.setattr(get_settings(), "openai_api_key", None)
    monkeypatch.setattr(get_settings(), "embedding_provider", "openai")
    assert (await ingest(db_session, r["id"]))["outcome"] == "failed"
    assert (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents/{r['id']}")).json()["errorCode"] == "not_configured"


async def test_stranded_documents_are_requeued_by_the_sweeper(client, db_session, monkeypatch):
    from app.kb import service

    kb = await create_kb(client)
    r = (await upload(client, kb["id"], "a.txt", REFUND)).json()
    async with db_session() as s:
        await s.execute(text("UPDATE kb_documents SET updated_at = now() - interval '1 hour'"))
        await s.commit()
    monkeypatch.setattr("app.core.database.AdminSessionLocal", db_session)
    with patch("app.kb.service.enqueue", new=AsyncMock(return_value=True)) as enq:
        out = await service.sweep_stranded()
    assert out["requeued"] == 1 and enq.await_count == 1
    d = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents/{r['id']}")).json()
    assert d["status"] == "pending"


# -------------------------------------------------------------------- deletion


async def test_document_deletion_removes_chunks_vectors_and_blob(client, db_session):
    kb = await create_kb(client)
    d1, _ = await upload_and_ingest(client, db_session, kb["id"], "a.txt", REFUND)
    d2, _ = await upload_and_ingest(client, db_session, kb["id"], "b.txt", SHIPPING)
    assert await count(db_session, KbChunk) >= 2 and await count(db_session, KbDocumentBlob) == 2
    assert (await client.delete(f"{BASE}/knowledge-bases/{kb['id']}/documents/{d1['id']}")).status_code == 204
    assert await count(db_session, KbChunk, document_id=uuid.UUID(d1["id"])) == 0
    assert await count(db_session, KbChunk, document_id=uuid.UUID(d2["id"])) > 0  # others untouched
    assert await count(db_session, KbDocumentBlob) == 1
    assert (await client.delete(f"{BASE}/knowledge-bases/{kb['id']}/documents/{d1['id']}")).status_code == 404


async def test_kb_deletion_cleans_everything_including_agent_assignments(client, db_session):
    from tests.tool_helpers import agent_payload

    kb = await create_kb(client)
    await upload_and_ingest(client, db_session, kb["id"], "a.txt", REFUND)
    payload = agent_payload([])
    payload["version"]["knowledge_bases"] = [{"knowledge_base_id": kb["id"], "retrieval_configuration": {}}]
    assert (await client.post(f"{BASE}/agents", json=payload)).status_code == 201
    assert (await client.get(f"{BASE}/knowledge-bases/{kb['id']}")).json()["assignedAgents"]
    assert (await client.delete(f"{BASE}/knowledge-bases/{kb['id']}")).status_code == 204
    for model in (KbChunk, KbDocument, KbDocumentBlob, KnowledgeBase, AgentKnowledgeBase):
        assert await count(db_session, model) == 0, model.__name__


# ------------------------------------------------------------------- retrieval


async def seed_kb(client, db_session, name="Handbook", **settings):
    kb = await create_kb(client, name, **settings)
    for fn, body in (("refund.txt", REFUND), ("shipping.txt", SHIPPING), ("holiday.txt", HOLIDAY)):
        await upload_and_ingest(client, db_session, kb["id"], fn, body)
    return kb


async def search(client, kb_id, query, **extra):
    r = await client.post(f"{BASE}/knowledge-bases/{kb_id}/search", json={"query": query, **extra})
    assert r.status_code == 200, r.text
    return r.json()


async def test_retrieval_ranks_relevant_chunks_with_citation_metadata(client, db_session):
    kb = await seed_kb(client, db_session)
    out = await search(client, kb["id"], "How long do I have to request a refund?")
    top = out["results"][0]
    assert top["filename"] == "refund.txt" and top["citation"] == "S1" and top["chunkId"] and top["documentId"]
    assert [r["citation"] for r in out["results"]] == [f"S{i}" for i in range(1, len(out["results"]) + 1)]
    scores = [r["score"] for r in out["results"]]
    assert scores == sorted(scores, reverse=True) and top["score"] > 0.3
    shipping = await search(client, kb["id"], "how many days does express shipping take")
    assert shipping["results"][0]["filename"] == "shipping.txt"


async def test_threshold_prevents_unrelated_padding_and_topk_limits(client, db_session):
    kb = await seed_kb(client, db_session)
    nothing = await search(client, kb["id"], "quantum chromodynamics lattice gauge")
    assert nothing["results"] == []  # no filler to reach top-K
    broad = await search(client, kb["id"], "policy", similarityThreshold=0.0, topK=2)
    assert len(broad["results"]) == 2
    strict = await search(client, kb["id"], "refund", similarityThreshold=0.99)
    assert strict["results"] == []
    for bad in ({"topK": 0}, {"similarityThreshold": 2}, {"query": ""}):
        r = await client.post(f"{BASE}/knowledge-bases/{kb['id']}/search", json={"query": "x", **bad})
        assert r.status_code == 422


async def test_metadata_filter_and_lexical_rerank(client, db_session):
    kb = await seed_kb(client, db_session)
    docs = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents")).json()["items"]
    ship = next(d for d in docs if d["filename"] == "shipping.txt")
    out = await search(client, kb["id"], "policy", similarityThreshold=0.0, documentIds=[ship["id"]])
    assert {r["filename"] for r in out["results"]} == {"shipping.txt"}
    await client.patch(f"{BASE}/knowledge-bases/{kb['id']}", json={"retrievalSettings": {"rerank": "lexical"}})
    assert (await search(client, kb["id"], "refund within 30 days"))["results"][0]["filename"] == "refund.txt"


async def test_disabled_kb_returns_nothing_for_agents_but_admin_test_is_flagged(client, db_session):
    kb = await seed_kb(client, db_session)
    await client.patch(f"{BASE}/knowledge-bases/{kb['id']}", json={"enabled": False})
    out = await search(client, kb["id"], "refund policy")
    assert out["results"] == [] and out["enabled"] is False


async def test_pdf_page_numbers_flow_into_results(client, db_session):
    kb = await create_kb(client)
    await upload_and_ingest(client, db_session, kb["id"], "book.pdf",
                            make_pdf(["Alpha introduction text", "Warranty covers manufacturing defects for two years"]), "application/pdf")
    top = (await search(client, kb["id"], "warranty manufacturing defects"))["results"][0]
    assert top["filename"] == "book.pdf" and top["page"] == "2"


# ----------------------------------------------------------- tenant isolation


async def test_other_tenants_cannot_see_or_touch_knowledge(client, db_session, make_tenant, as_tenant):
    kb = await seed_kb(client, db_session)
    docs = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents")).json()["items"]
    d = docs[0]["id"]
    t2, u2, r2 = await make_tenant("tenant-kb2", "kb2@example.com")
    as_tenant(t2, u2, r2)
    assert (await client.get(f"{BASE}/knowledge-bases")).json()["items"] == []
    for method, url, kw in [
        ("get", f"/knowledge-bases/{kb['id']}", {}), ("patch", f"/knowledge-bases/{kb['id']}", {"json": {"name": "x"}}),
        ("delete", f"/knowledge-bases/{kb['id']}", {}), ("get", f"/knowledge-bases/{kb['id']}/documents", {}),
        ("get", f"/knowledge-bases/{kb['id']}/documents/{d}", {}), ("delete", f"/knowledge-bases/{kb['id']}/documents/{d}", {}),
        ("get", f"/knowledge-bases/{kb['id']}/documents/{d}/chunks", {}),
        ("post", f"/knowledge-bases/{kb['id']}/documents/{d}/reprocess", {}),
        ("post", f"/knowledge-bases/{kb['id']}/search", {"json": {"query": "refund"}}),
    ]:
        r = await getattr(client, method)(BASE + url, **kw)
        assert r.status_code == 404, (method, url, r.status_code)
    assert (await upload(client, kb["id"], "x.txt", HOLIDAY)).status_code == 404


async def test_retrieval_sql_enforces_tenant_and_kb_scope_in_the_query_itself(client, db_session, make_tenant):
    kb_a = await seed_kb(client, db_session, "A-kb")
    t2, u2, r2 = await make_tenant("tenant-kb3", "kb3@example.com")
    tid_a = await tenant_a(db_session)
    # identical content in tenant B
    async with db_session() as s:
        kb_b = KnowledgeBase(tenant_id=t2, name="B-kb", retrieval_settings={})
        s.add(kb_b)
        await s.flush()
        doc = KbDocument(tenant_id=t2, knowledge_base_id=kb_b.id, filename="refund.txt", extension=".txt",
                         mime_type="text/plain", size_bytes=1, content_hash="b" * 64, status="ready", chunk_count=1)
        s.add(doc)
        await s.flush()
        vec = (await install_embedder().embed([REFUND.decode()]))[0]
        s.add(KbChunk(id=uuid.uuid4(), tenant_id=t2, knowledge_base_id=kb_b.id, document_id=doc.id, chunk_index=0,
                      content="TENANT B SECRET refund", content_hash="c" * 64, embedding=vec,
                      embedding_model="hash-embed-test", char_count=10))
        await s.commit()
        kb_b_id = kb_b.id

    statements: list[str] = []
    async with db_session() as s:
        bind = s.bind.sync_engine

        def spy(conn, cursor, statement, params, context, executemany):
            statements.append(statement)

        event.listen(bind, "before_cursor_execute", spy)
        try:
            params = RetrievalParams(top_k=10, threshold=0.0)
            res = await retrieve(s, tenant_id=tid_a, knowledge_base_ids=[uuid.UUID(kb_a["id"])],
                                 query="refund policy", params=params)
            assert res.results and all("TENANT B" not in c.content for c in res.results)
            # Asking tenant A's context for tenant B's KB yields nothing (authorised ids are tenant-scoped)
            assert (await retrieve(s, tenant_id=tid_a, knowledge_base_ids=[kb_b_id], query="refund",
                                   params=params)).results == []
            # Even if the authorisation step were bypassed by a bug, the main query itself filters by tenant.
            with patch("app.kb.retrieval.authorized_knowledge_bases", new=AsyncMock(return_value=[kb_b_id])):
                leaked = await retrieve(s, tenant_id=tid_a, knowledge_base_ids=[kb_b_id], query="refund", params=params)
            assert leaked.results == []
        finally:
            event.remove(bind, "before_cursor_execute", spy)
    sql = next(st for st in statements if "kb_chunks c" in st and "<=>" in st)
    assert "c.tenant_id = " in sql and "d.tenant_id = " in sql and "knowledge_base_id = ANY" in sql
    assert "ORDER BY" in sql and "LIMIT" in sql and "<=>" in sql.split("WHERE")[1].split("ORDER BY")[0]  # threshold in SQL


async def test_row_level_security_on_knowledge_tables_for_app_role(client, db_session, app_role_sessionmaker, make_tenant):
    kb = await seed_kb(client, db_session)
    tid = await tenant_a(db_session)
    t2, _, _ = await make_tenant("tenant-kb4", "kb4@example.com")
    async with app_role_sessionmaker() as s:
        for table in ("knowledge_bases", "kb_documents", "kb_document_blobs", "kb_chunks"):
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0  # no context => nothing
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(t2)})
        for table in ("knowledge_bases", "kb_documents", "kb_document_blobs", "kb_chunks"):
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0  # other tenant => nothing
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tid)})
        assert (await s.execute(text("SELECT count(*) FROM kb_chunks"))).scalar_one() > 0
        with pytest.raises(Exception):  # WITH CHECK: cannot write another tenant's rows
            await s.execute(text(
                "INSERT INTO knowledge_bases (id, tenant_id, name, retrieval_settings, enabled) "
                "VALUES (gen_random_uuid(), :t, 'sneaky', '{}', true)"), {"t": str(t2)})
    assert kb["id"]


async def test_full_flow_under_the_rls_enforced_app_role(client, db_session, app_role_sessionmaker):
    """Ingestion + retrieval through the restricted role (what production runs as)."""
    kb = await create_kb(client)
    r = (await upload(client, kb["id"], "a.txt", REFUND)).json()
    tid = await tenant_a(db_session)
    assert (await process_document(uuid.UUID(r["id"]), tid, 1, session_factory=app_role_sessionmaker))["outcome"] == "ready"
    async with app_role_sessionmaker() as s:
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tid)})
        res = await retrieve(s, tenant_id=tid, knowledge_base_ids=[uuid.UUID(kb["id"])], query="refund within 30 days",
                             params=RetrievalParams(top_k=3, threshold=0.2))
    assert res.results and res.results[0].filename == "a.txt"


async def test_config_endpoint_reports_embedding_setup(client):
    cfg = (await client.get(f"{BASE}/knowledge-bases/config")).json()
    assert cfg["embedding"]["configured"] and cfg["embedding"]["dimensions"] == 768
    assert ".pdf" in cfg["supportedExtensions"] and cfg["ocr"]["supported"] is False
