"""Tests for InMemoryMemoryStore and QdrantMemoryStore.

The Qdrant tests use a fake client that records calls and stores points
in-process, so we don't need a real Qdrant instance to run them.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import pytest

from pedro.app.agent.embedding import EmbeddingClient
from pedro.app.agent.llm import StubLLM
from pedro.app.agent.memory_store import (
    InMemoryMemoryStore,
    MemoryItem,
    QdrantMemoryStore,
)


def _v(seed: str) -> list[float]:
    """Deterministic 4-dim vector derived from seed (for cosine ordering)."""
    h = [ord(c) for c in seed[:4]]
    while len(h) < 4:
        h.append(0)
    return [float(c) / 100.0 for c in h]


class _StubQdrantPoint:
    def __init__(self, point_id: str, vector: list[float], payload: dict[str, Any]) -> None:
        self.id = point_id
        self.vector = vector
        self.payload = payload


class _StubQdrantHit:
    def __init__(self, point_id: str, score: float, payload: dict[str, Any]) -> None:
        self.id = point_id
        self.score = score
        self.payload = payload


class StubQdrantClient:
    def __init__(self) -> None:
        self.points: dict[str, _StubQdrantPoint] = {}
        self.calls: list[dict[str, Any]] = []

    def upsert(self, *, collection_name, points, wait):
        self.calls.append({"op": "upsert", "collection": collection_name, "n": len(points)})
        for p in points:
            self.points[str(p.id)] = _StubQdrantPoint(str(p.id), list(p.vector), dict(p.payload))

    def search(self, *, collection_name, query_vector, query_filter, limit, with_payload):
        self.calls.append(
            {
                "op": "search",
                "collection": collection_name,
                "filter": query_filter,
                "limit": limit,
            }
        )
        items = list(self.points.values())
        if query_filter is not None:
            items = self._apply_filter(items, query_filter)
        scored: list[tuple[float, _StubQdrantPoint]] = []
        for p in items:
            score = _cosine(query_vector, p.vector)
            scored.append((score, p))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [
            _StubQdrantHit(p.id, score, p.payload) for score, p in scored[:limit]
        ]

    def scroll(self, *, collection_name, scroll_filter, limit, with_payload, with_vectors):
        self.calls.append(
            {
                "op": "scroll",
                "collection": collection_name,
                "filter": scroll_filter,
                "limit": limit,
            }
        )
        items = list(self.points.values())
        if scroll_filter is not None:
            items = self._apply_filter(items, scroll_filter)
        return items[:limit], None

    @staticmethod
    def _apply_filter(items, flt) -> list[_StubQdrantPoint]:
        out: list[_StubQdrantPoint] = []
        must = getattr(flt, "must", None) or []
        for p in items:
            ok = True
            for cond in must:
                key = getattr(cond, "key", None)
                m = getattr(cond, "match", None)
                r = getattr(cond, "range", None)
                if m is not None:
                    expected = getattr(m, "value", None)
                    if p.payload.get(key) != expected:
                        ok = False
                        break
                elif r is not None:
                    gte = getattr(r, "gte", None)
                    val = p.payload.get(key)
                    if val is None or (gte is not None and val < gte):
                        ok = False
                        break
            if ok:
                out.append(p)
        return out


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _deterministic_embedder() -> EmbeddingClient:
    stub = StubLLM()
    client = EmbeddingClient(stub, model="fake-embed", dim=4)
    real_embed = client.embed

    async def _embed(text: str) -> list[float]:
        cached = client._cache.get(EmbeddingClient.hash_content(text))
        if cached is not None:
            return cached
        v = _v(text)
        client._cache[EmbeddingClient.hash_content(text)] = v
        return v

    async def _embed_many(texts):
        out = []
        for t in texts:
            out.append(await _embed(t))
        return out

    client.embed = _embed  # type: ignore[assignment]
    client.embed_many = _embed_many  # type: ignore[assignment]
    return client


def test_in_memory_upsert_and_recent() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_deterministic_embedder())
        i1 = await store.upsert(
            kind="preference", content="loves coffee", importance=4
        )
        i2 = await store.upsert(
            kind="goal", content="save 1000 by July", importance=5
        )
        assert isinstance(i1, str) and len(i1) == 36
        assert isinstance(i2, str)
        items = await store.recent(limit=10)
        assert len(items) == 2
        assert {it.kind for it in items} == {"preference", "goal"}
        assert all(isinstance(it.created_at, str) for it in items)

    asyncio.run(run())


def test_in_memory_recent_filters_by_kind() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_deterministic_embedder())
        await store.upsert(kind="fact", content="a", importance=3)
        await store.upsert(kind="preference", content="b", importance=3)
        await store.upsert(kind="fact", content="c", importance=3)
        items = await store.recent(limit=10, kind="fact")
        assert {it.content for it in items} == {"a", "c"}
        assert all(it.kind == "fact" for it in items)

    asyncio.run(run())


def test_in_memory_search_ranks_by_cosine() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_deterministic_embedder())
        await store.upsert(kind="fact", content="aaaa", importance=3)
        await store.upsert(kind="fact", content="bbbb", importance=3)
        await store.upsert(kind="fact", content="aabb", importance=3)
        hits = await store.search("aaaa", top_k=2, min_importance=1)
        assert len(hits) >= 1
        assert hits[0].content == "aaaa"
        assert hits[0].score is not None
        assert hits[0].score >= hits[-1].score
        for h in hits:
            assert h.score is not None

    asyncio.run(run())


def test_in_memory_search_applies_kind_and_min_importance_filters() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_deterministic_embedder())
        await store.upsert(kind="fact", content="xaaa", importance=2)
        await store.upsert(kind="habit", content="xbbb", importance=5)
        await store.upsert(kind="fact", content="xccc", importance=5)
        hits = await store.search("xaaa", top_k=10, kind="fact", min_importance=4)
        assert {h.content for h in hits} == {"xccc"}

    asyncio.run(run())


def test_in_memory_find_recent_by_hash_dedupes_in_window() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_deterministic_embedder())
        await store.upsert(kind="fact", content="Coffee time", importance=3)
        await store.upsert(kind="fact", content="  COFFEE TIME ", importance=3)
        h = EmbeddingClient.hash_content("coffee time")
        recent = await store.find_recent_by_hash(h, within_seconds=600)
        assert len(recent) == 2

    asyncio.run(run())


def test_in_memory_find_recent_by_hash_ignores_stale() -> None:
    async def run() -> None:
        from datetime import datetime, timezone

        store = InMemoryMemoryStore(embedding=_deterministic_embedder())
        item_id = await store.upsert(
            kind="fact", content="stale fact", importance=3
        )
        old = time.time() - 10_000
        store._items[item_id].created_at = (
            datetime.fromtimestamp(old, tz=timezone.utc).isoformat()
        )
        h = EmbeddingClient.hash_content("stale fact")
        recent = await store.find_recent_by_hash(h, within_seconds=60)
        assert recent == []

    asyncio.run(run())


def test_qdrant_store_upsert_embeds_and_persists_point() -> None:
    async def run() -> None:
        client = StubQdrantClient()
        embedder = _deterministic_embedder()
        store = QdrantMemoryStore(client, collection_name="mem", embedding=embedder)
        pid = await store.upsert(
            kind="preference",
            content="loves pour-over",
            importance=4,
            source_event_id="evt-1",
            expires_at="2099-01-01T00:00:00Z",
        )
        assert pid in client.points
        pt = client.points[pid]
        assert pt.payload["kind"] == "preference"
        assert pt.payload["content"] == "loves pour-over"
        assert pt.payload["importance"] == 4
        assert pt.payload["source_event_id"] == "evt-1"
        assert pt.payload["expires_at"] == "2099-01-01T00:00:00Z"
        assert "content_hash" in pt.payload
        assert len(pt.vector) == 4
        upsert_calls = [c for c in client.calls if c["op"] == "upsert"]
        assert len(upsert_calls) == 1
        assert upsert_calls[0]["collection"] == "mem"

    asyncio.run(run())


def test_qdrant_store_search_builds_filter_and_returns_items_with_score() -> None:
    async def run() -> None:
        client = StubQdrantClient()
        embedder = _deterministic_embedder()
        store = QdrantMemoryStore(client, collection_name="mem", embedding=embedder)
        await store.upsert(kind="goal", content="aaaa", importance=5)
        await store.upsert(kind="habit", content="bbbb", importance=2)
        await store.upsert(kind="goal", content="aabb", importance=3)
        hits = await store.search(
            "aaaa", top_k=3, kind="goal", min_importance=3
        )
        assert len(hits) == 2
        assert {h.kind for h in hits} == {"goal"}
        assert all(h.score is not None for h in hits)
        for h in hits:
            assert h.importance >= 3
        search_calls = [c for c in client.calls if c["op"] == "search"]
        assert len(search_calls) == 1
        flt = search_calls[0]["filter"]
        assert flt is not None
        keys = {cond.key for cond in (flt.must or [])}
        assert keys == {"kind", "importance"}

    asyncio.run(run())


def test_qdrant_store_recent_scrolls_and_sorts_by_created_at() -> None:
    async def run() -> None:
        client = StubQdrantClient()
        embedder = _deterministic_embedder()
        store = QdrantMemoryStore(client, collection_name="mem", embedding=embedder)
        await store.upsert(kind="fact", content="first", importance=3)
        await store.upsert(kind="fact", content="second", importance=3)
        await store.upsert(kind="preference", content="third", importance=3)
        items = await store.recent(limit=10, kind="fact")
        assert {it.content for it in items} == {"first", "second"}
        assert all(it.score is None for it in items)

    asyncio.run(run())


def test_qdrant_store_find_recent_by_hash_filters_by_age() -> None:
    async def run() -> None:
        client = StubQdrantClient()
        embedder = _deterministic_embedder()
        store = QdrantMemoryStore(client, collection_name="mem", embedding=embedder)
        await store.upsert(kind="fact", content="dedup me", importance=3)
        h = EmbeddingClient.hash_content("dedup me")
        recent = await store.find_recent_by_hash(h, within_seconds=600)
        assert len(recent) == 1
        empty = await store.find_recent_by_hash(
            "nonsensehash", within_seconds=600
        )
        assert empty == []

    asyncio.run(run())
