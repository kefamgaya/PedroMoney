"""Embedding client with content-hash caching.

Wraps an `LLMClient` to produce embeddings via the OpenAI-compatible
`/embeddings` endpoint. Caches results by SHA-256(content) so repeated
extraction runs (e.g. re-embedding the same memory) are free.
"""

from __future__ import annotations

import hashlib
from typing import Protocol


class _Embeddable(Protocol):
    async def embeddings(
        self, texts: list[str], *, model: str | None = None
    ) -> list[list[float]]: ...


class EmbeddingClient:
    def __init__(
        self,
        backend: _Embeddable,
        *,
        model: str = "text-embedding-3-small",
        dim: int = 1536,
    ) -> None:
        self._backend = backend
        self._model = model
        self._dim = dim
        self._cache: dict[str, list[float]] = {}

    @property
    def model(self) -> str:
        return self._model

    @property
    def dim(self) -> int:
        return self._dim

    @staticmethod
    def hash_content(text: str) -> str:
        return hashlib.sha256(text.strip().lower().encode("utf-8")).hexdigest()

    async def embed(self, text: str) -> list[float]:
        key = self.hash_content(text)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        result = await self._embed_batch([text])
        vec = result[0] if result else [0.0] * self._dim
        self._cache[key] = vec
        return vec

    async def embed_many(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float] | None] = [None] * len(texts)
        missing: list[tuple[int, str]] = []
        for i, t in enumerate(texts):
            key = self.hash_content(t)
            cached = self._cache.get(key)
            if cached is not None:
                out[i] = cached
            else:
                missing.append((i, t))
        if missing:
            new_vecs = await self._embed_batch([t for _, t in missing])
            for (i, t), vec in zip(missing, new_vecs):
                self._cache[self.hash_content(t)] = vec
                out[i] = vec
        return [v if v is not None else [0.0] * self._dim for v in out]

    async def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        return await self._backend.embeddings(texts, model=self._model)

    def clear_cache(self) -> None:
        self._cache.clear()
