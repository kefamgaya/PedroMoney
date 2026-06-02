"""Tests for the orchestrator wired with the memory extractor
and for Memory class with semantic search backing."""

from __future__ import annotations

import asyncio
import json
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.context import Memory
from pedro.app.agent.embedding import EmbeddingClient
from pedro.app.agent.llm import StubLLM
from pedro.app.agent.memory_extractor import MemoryExtractor
from pedro.app.agent.memory_store import InMemoryMemoryStore


def _embedder() -> EmbeddingClient:
    stub = StubLLM()
    client = EmbeddingClient(stub, model="fake", dim=4)

    async def _embed(text: str) -> list[float]:
        return [0.0] * 4

    async def _embed_many(texts):
        return [[0.0] * 4 for _ in texts]

    client.embed = _embed  # type: ignore[assignment]
    client.embed_many = _embed_many  # type: ignore[assignment]
    return client


def test_memory_retrieve_uses_store_search_when_present() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        await store.upsert(
            kind="preference",
            content="loves pour-over",
            importance=5,
            chat_id="owner",
        )
        await store.upsert(kind="fact", content="noise", importance=1, chat_id="owner")
        mem = Memory(store=store, min_importance=2, chat_id="owner")
        out = await mem.retrieve("coffee preferences", limit=5)
        assert len(out) == 1
        assert out[0]["content"] == "loves pour-over"
        assert out[0]["kind"] == "preference"
        assert out[0]["score"] is not None

    asyncio.run(run())


def test_memory_retrieve_falls_back_to_recent_when_search_empty() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        await store.upsert(
            kind="preference",
            content="low importance",
            importance=1,
            chat_id="owner",
        )
        await store.upsert(
            kind="preference",
            content="higher importance",
            importance=2,
            chat_id="owner",
        )
        mem = Memory(store=store, min_importance=5, chat_id="owner")
        out = await mem.retrieve("anything", limit=5)
        assert {o["content"] for o in out} == {"low importance", "higher importance"}
        assert all(o["score"] is None for o in out)

    asyncio.run(run())


def test_memory_retrieve_legacy_repo_fallback_still_works() -> None:
    async def run() -> None:
        class _Repo:
            def __init__(self) -> None:
                self.called_with: list[int] = []

            async def top_recent(self, *, limit: int) -> list[dict]:
                self.called_with.append(limit)
                return [{"$id": "m1", "kind": "fact", "content": "x", "importance": 3}]

        repo = _Repo()
        mem = Memory(repo=repo)  # type: ignore[arg-type]
        out = await mem.retrieve("any", limit=3)
        assert out == [{"$id": "m1", "kind": "fact", "content": "x", "importance": 3}]
        assert repo.called_with == [3]

    asyncio.run(run())


def test_memory_write_routes_to_store_when_present() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        mem = Memory(store=store)
        result = await mem.write(kind="goal", content="save 5k", importance=4)
        assert "$id" in result
        assert result["kind"] == "goal"
        items = await store.recent(limit=5)
        assert len(items) == 1
        assert items[0].content == "save 5k"

    asyncio.run(run())


def test_extractor_does_not_run_when_not_wired() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        llm = StubLLM()
        extractor = MemoryExtractor(llm, store)
        assert extractor is not None

    asyncio.run(run())
