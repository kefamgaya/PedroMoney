"""Tests for EmbeddingClient hash cache + batching."""

from __future__ import annotations

import asyncio
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import pytest

from pedro.app.agent.embedding import EmbeddingClient
from pedro.app.agent.llm import StubLLM


def test_hash_content_is_stable_under_whitespace_and_case() -> None:
    h1 = EmbeddingClient.hash_content("  I Hate Coffee  ")
    h2 = EmbeddingClient.hash_content("i hate coffee")
    h3 = EmbeddingClient.hash_content("I HATE COFFEE\t")
    assert h1 == h2 == h3
    assert len(h1) == 64


def test_hash_content_differs_for_different_text() -> None:
    a = EmbeddingClient.hash_content("hello world")
    b = EmbeddingClient.hash_content("hello world!")
    assert a != b


def test_embed_calls_backend_on_miss() -> None:
    async def run() -> None:
        stub = StubLLM(
            scripted_embeddings=[[[0.1, 0.2, 0.3, 0.4]]],
        )
        client = EmbeddingClient(stub, model="text-embedding-3-small", dim=4)
        vec = await client.embed("hello")
        assert vec == [0.1, 0.2, 0.3, 0.4]
        assert len(stub.embedding_calls) == 1
        assert stub.embedding_calls[0]["texts"] == ["hello"]
        assert stub.embedding_calls[0]["model"] == "text-embedding-3-small"

    asyncio.run(run())


def test_embed_caches_by_content_hash() -> None:
    async def run() -> None:
        stub = StubLLM(scripted_embeddings=[[[0.1, 0.2, 0.3, 0.4]]])
        client = EmbeddingClient(stub, dim=4)
        a = await client.embed("  HELLO")
        b = await client.embed("hello  ")
        c = await client.embed("Hello")
        assert a == b == c == [0.1, 0.2, 0.3, 0.4]
        assert len(stub.embedding_calls) == 1

    asyncio.run(run())


def test_embed_returns_cached_value_when_backend_exhausted() -> None:
    async def run() -> None:
        stub = StubLLM()
        client = EmbeddingClient(stub, dim=4)
        cached_vec = [0.5, 0.6, 0.7, 0.8]
        client._cache[EmbeddingClient.hash_content("solo")] = cached_vec
        v = await client.embed("solo")
        assert v == cached_vec
        assert len(stub.embedding_calls) == 0

    asyncio.run(run())


def test_embed_many_batches_only_missing_keys() -> None:
    async def run() -> None:
        stub = StubLLM(
            scripted_embeddings=[
                [[0.9, 0.9, 0.9, 0.9]],
                [[0.1, 0.1, 0.1, 0.1], [0.1, 0.1, 0.1, 0.1]],
            ],
        )
        client = EmbeddingClient(stub, dim=4)
        a = await client.embed("alpha")
        assert a == [0.9, 0.9, 0.9, 0.9]
        vecs = await client.embed_many(["alpha", "beta", "ALPHA", "  beta  "])
        assert vecs == [
            [0.9, 0.9, 0.9, 0.9],
            [0.1, 0.1, 0.1, 0.1],
            [0.9, 0.9, 0.9, 0.9],
            [0.1, 0.1, 0.1, 0.1],
        ]
        assert len(stub.embedding_calls) == 2
        assert stub.embedding_calls[1]["texts"] == ["beta", "  beta  "]

    asyncio.run(run())


def test_embed_many_empty_input_skips_backend() -> None:
    async def run() -> None:
        stub = StubLLM()
        client = EmbeddingClient(stub, dim=4)
        result = await client.embed_many([])
        assert result == []
        assert len(stub.embedding_calls) == 0

    asyncio.run(run())


def test_clear_cache_drops_entries() -> None:
    async def run() -> None:
        stub = StubLLM(
            scripted_embeddings=[
                [[0.1, 0.2, 0.3, 0.4]],
                [[0.5, 0.6, 0.7, 0.8]],
            ],
        )
        client = EmbeddingClient(stub, dim=4)
        v1 = await client.embed("hello")
        client.clear_cache()
        v2 = await client.embed("hello")
        assert v1 == [0.1, 0.2, 0.3, 0.4]
        assert v2 == [0.5, 0.6, 0.7, 0.8]
        assert len(stub.embedding_calls) == 2

    asyncio.run(run())


def test_embed_propagates_backend_failure() -> None:
    async def run() -> None:
        class _Boom:
            async def embeddings(self, texts, *, model=None):
                raise RuntimeError("upstream 502")

        client = EmbeddingClient(_Boom(), dim=4)
        with pytest.raises(RuntimeError, match="upstream 502"):
            await client.embed("nope")

    asyncio.run(run())
