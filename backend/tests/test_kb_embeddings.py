import json

import httpx
import pytest

from app.core.config import get_settings
from app.kb import embeddings as emb
from app.kb.embeddings import EmbeddingError, OpenAICompatibleEmbeddings, get_embedding_provider

pytestmark = pytest.mark.asyncio
DIM = 8


def provider(**kw) -> OpenAICompatibleEmbeddings:
    base = dict(name="openai", base_url="https://api.test/v1", model="text-embedding-3-small", dimensions=DIM,
                api_key="sk-test-key", send_dimensions=True, batch_size=64, timeout=5, max_retries=3)
    base.update(kw)
    p = OpenAICompatibleEmbeddings(**base)
    p._sleep = staticmethod(lambda s: _noop(s))  # no real sleeping in tests
    return p


async def _noop(_):
    return None


def mock_http(monkeypatch, handler):
    real = httpx.AsyncClient

    class Client(real):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    monkeypatch.setattr(emb.httpx, "AsyncClient", Client)


def ok(request: httpx.Request):
    inputs = json.loads(request.content)["input"]
    return httpx.Response(200, json={"data": [{"index": i, "embedding": [float(i)] * DIM} for i in range(len(inputs))]})


async def test_batches_requests_and_preserves_order(monkeypatch):
    seen = []

    def h(request):
        seen.append(json.loads(request.content))
        return ok(request)

    mock_http(monkeypatch, h)
    vecs = await provider(batch_size=64).embed([f"t{i}" for i in range(130)])
    assert [len(s["input"]) for s in seen] == [64, 64, 2] and len(vecs) == 130
    assert vecs[65][0] == 1.0  # index within its own batch
    assert all(s["model"] == "text-embedding-3-small" and s["dimensions"] == DIM for s in seen)


async def test_auth_header_and_ollama_style_omits_dimensions(monkeypatch):
    seen = []
    mock_http(monkeypatch, lambda r: (seen.append(r), ok(r))[1])
    await provider().embed(["a"])
    await provider(api_key=None, send_dimensions=False, name="ollama").embed(["a"])
    assert seen[0].headers["authorization"] == "Bearer sk-test-key"
    assert "authorization" not in seen[1].headers and "dimensions" not in json.loads(seen[1].content)


async def test_transient_failures_are_retried_then_succeed(monkeypatch):
    calls = {"n": 0}

    def h(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "1"})
        if calls["n"] == 2:
            return httpx.Response(503)
        return ok(request)

    mock_http(monkeypatch, h)
    assert len(await provider().embed(["a"])) == 1 and calls["n"] == 3


async def test_retries_are_bounded_and_error_is_retryable(monkeypatch):
    calls = {"n": 0}
    mock_http(monkeypatch, lambda r: (calls.__setitem__("n", calls["n"] + 1), httpx.Response(500))[1])
    with pytest.raises(EmbeddingError) as e:
        await provider(max_retries=2).embed(["a"])
    assert calls["n"] == 3 and e.value.retryable


async def test_permanent_errors_are_not_retried_and_do_not_leak_key(monkeypatch):
    calls = {"n": 0}
    mock_http(monkeypatch, lambda r: (calls.__setitem__("n", calls["n"] + 1), httpx.Response(401, json={"error": "bad sk-test-key"}))[1])
    with pytest.raises(EmbeddingError) as e:
        await provider().embed(["a"])
    assert calls["n"] == 1 and not e.value.retryable and e.value.code == "provider_auth"
    assert "sk-test-key" not in str(e.value)


async def test_timeout_and_network_errors_map_to_retryable(monkeypatch):
    def h(request):
        raise httpx.ReadTimeout("slow", request=request)

    mock_http(monkeypatch, h)
    with pytest.raises(EmbeddingError) as e:
        await provider(max_retries=1).embed(["a"])
    assert e.value.code == "provider_timeout" and e.value.retryable


async def test_dimension_mismatch_from_provider_is_rejected(monkeypatch):
    mock_http(monkeypatch, lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]}))
    with pytest.raises(EmbeddingError) as e:
        await provider().embed(["a"])
    assert e.value.code == "dimension_mismatch"


async def test_wrong_vector_count_is_rejected(monkeypatch):
    mock_http(monkeypatch, lambda r: httpx.Response(200, json={"data": []}))
    with pytest.raises(EmbeddingError) as e:
        await provider().embed(["a"])
    assert e.value.code == "bad_response"


async def test_provider_selection_from_settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "embedding_provider", "openai")
    monkeypatch.setattr(s, "openai_api_key", None)
    with pytest.raises(EmbeddingError) as e:
        get_embedding_provider()
    assert e.value.code == "not_configured"
    monkeypatch.setattr(s, "openai_api_key", "sk-x")
    p = get_embedding_provider()
    assert (p.name, p.model, p.dimensions, p.send_dimensions) == ("openai", "text-embedding-3-small", 768, True)
    monkeypatch.setattr(s, "embedding_provider", "ollama")
    p = get_embedding_provider()
    assert (p.name, p.model, p.api_key, p.send_dimensions) == ("ollama", "nomic-embed-text", None, False)


async def test_column_dimension_must_match_configuration(db_session, monkeypatch):
    emb._column_dims = None
    monkeypatch.setattr(get_settings(), "embedding_dimensions", 1536)
    emb.set_embedding_provider(None)
    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-x")
    async with db_session() as s:
        with pytest.raises(EmbeddingError) as e:
            await emb.assert_column_dimensions(s)
    assert e.value.code == "dimension_mismatch" and "768" in str(e.value)
    emb._column_dims = None


async def test_task_prefixes_applied_for_models_that_need_them(monkeypatch):
    seen = []
    mock_http(monkeypatch, lambda r: (seen.append(json.loads(r.content)["input"]), ok(r))[1])
    p = provider(document_prefix="search_document: ", query_prefix="search_query: ")
    await p.embed(["doc text"])
    await p.embed(["question"], is_query=True)
    assert seen == [["search_document: doc text"], ["search_query: question"]]
    s = get_settings()
    monkeypatch.setattr(s, "embedding_provider", "ollama")
    monkeypatch.setattr(s, "embedding_document_prefix", None)
    monkeypatch.setattr(s, "embedding_query_prefix", None)
    q = get_embedding_provider()
    assert (q.document_prefix, q.query_prefix) == ("search_document: ", "search_query: ")  # nomic default
    monkeypatch.setattr(s, "embedding_query_prefix", "")
    monkeypatch.setattr(s, "embedding_document_prefix", "")
    assert get_embedding_provider().query_prefix == ""
