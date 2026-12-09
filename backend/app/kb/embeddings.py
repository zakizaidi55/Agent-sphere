"""Embedding provider abstraction.

`EmbeddingProvider.embed(texts)` returns one vector per text. The shipped
implementation speaks the OpenAI `/embeddings` wire format, which covers
OpenAI itself and local Ollama (`/v1/embeddings`); adding another vendor means
adding a class and one line in `get_embedding_provider`. API keys come from
settings (`OPENAI_API_KEY`), never from code. Dimensions are explicit and
validated against both the provider response and the pgvector column."""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import get_settings

LOGGER = logging.getLogger("agentsphere.embeddings")


class EmbeddingError(Exception):
    def __init__(self, message: str, *, retryable: bool = False, code: str = "embedding_error") -> None:
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class EmbeddingProvider(Protocol):
    name: str
    model: str
    dimensions: int

    async def embed(self, texts: list[str], *, is_query: bool = False) -> list[list[float]]: ...


@dataclass
class OpenAICompatibleEmbeddings:
    name: str
    base_url: str
    model: str
    dimensions: int
    api_key: str | None
    send_dimensions: bool  # OpenAI v3 models accept `dimensions`; Ollama does not
    batch_size: int
    timeout: float
    max_retries: int
    document_prefix: str = ""
    query_prefix: str = ""
    #: tokens the provider *reported* for the last embed() call (None = not reported)
    last_usage_tokens: int | None = None
    _sleep = staticmethod(asyncio.sleep)
    _batch_usage: int | None = None

    async def embed(self, texts: list[str], *, is_query: bool = False) -> list[list[float]]:
        # Some models (e.g. nomic-embed-text) are trained with task prefixes.
        prefix = self.query_prefix if is_query else self.document_prefix
        if prefix:
            texts = [prefix + t for t in texts]
        out: list[list[float]] = []
        total, complete = 0, True
        for i in range(0, len(texts), self.batch_size):
            out.extend(await self._embed_batch(texts[i:i + self.batch_size]))
            if self._batch_usage is None:
                complete = False
            else:
                total += self._batch_usage
        self.last_usage_tokens = total if (complete and texts) else None
        return out

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        body: dict = {"model": self.model, "input": batch}
        if self.send_dimensions:
            body["dimensions"] = self.dimensions
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        last: EmbeddingError | None = None
        for attempt in range(self.max_retries + 1):
            delay = None
            try:
                async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                    resp = await client.post(f"{self.base_url}/embeddings", json=body, headers=headers)
            except httpx.TimeoutException:
                last = EmbeddingError("Embedding provider timed out", retryable=True, code="provider_timeout")
            except httpx.HTTPError as exc:
                last = EmbeddingError(
                    f"Could not reach the embedding provider ({type(exc).__name__})", retryable=True,
                    code="provider_unreachable",
                )
            else:
                if resp.status_code == 200:
                    payload = resp.json()
                    usage = payload.get("usage") if isinstance(payload, dict) else None
                    tokens = (usage or {}).get("total_tokens", (usage or {}).get("prompt_tokens"))
                    self._batch_usage = tokens if isinstance(tokens, int) else None
                    return self._parse(payload, len(batch))
                retryable = resp.status_code in {408, 409, 429, 500, 502, 503, 504}
                if resp.status_code == 401:
                    last = EmbeddingError("Embedding provider rejected the API key", code="provider_auth")
                elif resp.status_code == 429:
                    last = EmbeddingError("Embedding provider rate limit reached", retryable=True, code="rate_limited")
                else:
                    last = EmbeddingError(
                        f"Embedding provider returned HTTP {resp.status_code}", retryable=retryable,
                        code="provider_error",
                    )
                ra = resp.headers.get("retry-after")
                if ra and ra.replace(".", "", 1).isdigit():
                    delay = min(float(ra), 30.0)
            if last is None or not last.retryable or attempt >= self.max_retries:
                break
            await self._sleep(delay if delay is not None else min(2 ** attempt, 20) + random.random() * 0.25)
        assert last is not None
        raise last

    def _parse(self, payload: dict, expected: int) -> list[list[float]]:
        data = payload.get("data")
        if not isinstance(data, list) or len(data) != expected:
            raise EmbeddingError("Embedding provider returned an unexpected number of vectors", code="bad_response")
        vectors = [d.get("embedding") for d in sorted(data, key=lambda d: d.get("index", 0))]
        for v in vectors:
            if not isinstance(v, list) or len(v) != self.dimensions:
                raise EmbeddingError(
                    f"Embedding dimension mismatch: provider returned "
                    f"{len(v) if isinstance(v, list) else 'invalid'}, configured {self.dimensions}",
                    code="dimension_mismatch",
                )
        return vectors


def _prefixes(model: str) -> dict[str, str]:
    """Explicit settings win; otherwise known models get their trained prefixes."""
    s = get_settings()
    doc, query = s.embedding_document_prefix, s.embedding_query_prefix
    if doc is None and query is None and model.startswith("nomic-embed-text"):
        doc, query = "search_document: ", "search_query: "
    return {"document_prefix": doc or "", "query_prefix": query or ""}


_provider_override: EmbeddingProvider | None = None


def set_embedding_provider(provider: EmbeddingProvider | None) -> None:
    """Test hook (deterministic mock provider)."""
    global _provider_override
    _provider_override = provider


def get_embedding_provider() -> EmbeddingProvider:
    if _provider_override is not None:
        return _provider_override
    s = get_settings()
    common = dict(
        dimensions=s.embedding_dimensions, batch_size=s.embedding_batch_size,
        timeout=float(s.embedding_timeout_seconds), max_retries=s.embedding_max_retries,
    )
    if s.embedding_provider == "ollama":
        base = (s.embedding_base_url or s.ollama_base_url).rstrip("/")
        model = s.ollama_embedding_model if s.embedding_model == "text-embedding-3-small" else s.embedding_model
        return OpenAICompatibleEmbeddings(
            name="ollama", base_url=base, model=model, api_key=None, send_dimensions=False,
            **_prefixes(model), **common,
        )
    if not s.openai_api_key:
        raise EmbeddingError(
            "OPENAI_API_KEY is not configured on the server (or set EMBEDDING_PROVIDER=ollama for local embeddings)",
            code="not_configured",
        )
    return OpenAICompatibleEmbeddings(
        name="openai", base_url=(s.embedding_base_url or "https://api.openai.com/v1").rstrip("/"),
        model=s.embedding_model, api_key=s.openai_api_key,
        send_dimensions=s.embedding_model.startswith("text-embedding-3"), **_prefixes(s.embedding_model), **common,
    )


_column_dims: int | None = None


async def assert_column_dimensions(db) -> None:
    """The configured dimensions must equal the pgvector column's."""
    global _column_dims
    from sqlalchemy import text

    if _column_dims is None:
        row = (await db.execute(text(
            "SELECT atttypmod FROM pg_attribute WHERE attrelid = 'kb_chunks'::regclass AND attname = 'embedding'"
        ))).scalar_one()
        _column_dims = int(row)
    configured = get_provider_dimensions()
    if _column_dims != configured:
        raise EmbeddingError(
            f"Embedding dimensions ({configured}) do not match the kb_chunks.embedding column ({_column_dims}). "
            "Change EMBEDDING_DIMENSIONS or migrate the column and re-embed.",
            code="dimension_mismatch",
        )


def get_provider_dimensions() -> int:
    return get_embedding_provider().dimensions
