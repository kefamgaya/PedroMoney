"""Tests for MemoryExtractor."""

from __future__ import annotations

import asyncio
import json
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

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


def _ok_payload(mems):
    return json.dumps({"memories": mems})


def test_extract_writes_memories_from_llm_output() -> None:
    async def run() -> None:
        llm = StubLLM(
            scripted=[
                _ok_payload(
                    [
                        {"kind": "preference", "content": "loves pour-over", "importance": 4},
                        {"kind": "goal", "content": "save 1000 by July", "importance": 5},
                    ]
                )
            ]
        )
        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(llm, store)
        result = await extractor.extract_and_store("user message", source_event_id="evt-1")
        assert len(result["fact_ids"]) == 2
        assert result["turn_id"]
        items = await store.recent(limit=10)
        assert {i.kind for i in items} == {"preference", "goal", "turn"}
        facts = [i for i in items if i.kind != "turn"]
        assert all(i.source_event_id == "evt-1" for i in facts)

    asyncio.run(run())


def test_extract_dedupes_against_recent_hash() -> None:
    async def run() -> None:
        llm = StubLLM(
            scripted=[
                _ok_payload(
                    [
                        {"kind": "preference", "content": "Loves Pour-Over", "importance": 4},
                    ]
                ),
                _ok_payload(
                    [
                        {"kind": "preference", "content": "  loves pour-over ", "importance": 5},
                    ]
                ),
            ]
        )
        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(llm, store)
        result1 = await extractor.extract_and_store("first turn")
        result2 = await extractor.extract_and_store("second turn")
        assert len(result1["fact_ids"]) == 1
        assert result2["fact_ids"] == []
        items = await store.recent(limit=10)
        facts = [i for i in items if i.kind == "preference"]
        assert len(facts) == 1

    asyncio.run(run())


def test_extract_skips_invalid_kinds_and_importance() -> None:
    async def run() -> None:
        llm = StubLLM(
            scripted=[
                _ok_payload(
                    [
                        {"kind": "secret", "content": "weird", "importance": 3},
                        {"kind": "preference", "content": "", "importance": 3},
                        {"kind": "preference", "content": "ok", "importance": 9},
                        {"kind": "preference", "content": "valid one", "importance": 3},
                    ]
                )
            ]
        )
        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(llm, store, max_memories=4)
        result = await extractor.extract_and_store("user")
        assert len(result["fact_ids"]) == 1
        items = await store.recent(limit=10)
        facts = [i for i in items if i.kind == "preference"]
        assert facts[0].content == "valid one"

    asyncio.run(run())


def test_extract_caps_at_max_memories() -> None:
    async def run() -> None:
        llm = StubLLM(
            scripted=[
                _ok_payload(
                    [
                        {"kind": "fact", "content": "a", "importance": 3},
                        {"kind": "fact", "content": "b", "importance": 3},
                        {"kind": "fact", "content": "c", "importance": 3},
                        {"kind": "fact", "content": "d", "importance": 3},
                        {"kind": "fact", "content": "e", "importance": 3},
                    ]
                )
            ]
        )
        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(llm, store, max_memories=2)
        result = await extractor.extract_and_store("user")
        assert len(result["fact_ids"]) == 2

    asyncio.run(run())


def test_extract_handles_invalid_json() -> None:
    async def run() -> None:
        llm = StubLLM(scripted=["not json at all"])
        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(llm, store)
        result = await extractor.extract_and_store("user")
        assert result["fact_ids"] == []
        assert result["turn_id"]
        items = await store.recent(limit=10)
        assert all(i.kind == "turn" for i in items)

    asyncio.run(run())


def test_extract_recovers_from_embedded_json_in_prose() -> None:
    async def run() -> None:
        llm = StubLLM(
            scripted=[
                'Here you go: {"memories": [{"kind": "habit", "content": "runs 3x a week", "importance": 3}]} cheers'
            ]
        )
        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(llm, store)
        result = await extractor.extract_and_store("user")
        assert len(result["fact_ids"]) == 1
        items = await store.recent(limit=10)
        facts = [i for i in items if i.kind == "habit"]
        assert facts[0].content == "runs 3x a week"

    asyncio.run(run())


def test_extract_swallows_llm_error() -> None:
    async def run() -> None:
        class _Boom:
            async def chat(self, messages, **kwargs):
                raise RuntimeError("upstream down")

        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(_Boom(), store)  # type: ignore[arg-type]
        result = await extractor.extract_and_store("user")
        assert result["fact_ids"] == []
        assert result["turn_id"]
        items = await store.recent(limit=10)
        assert any(i.kind == "turn" and i.content == "user" for i in items)

    asyncio.run(run())


def test_extract_importance_scales_by_intent() -> None:
    async def run() -> None:
        llm = StubLLM(scripted=["not json"])
        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(llm, store)

        await extractor.extract_and_store("just chatting", intent="bestie_chat")
        await extractor.extract_and_store("spent 5k on lunch", intent="add_transaction")

        items = await store.recent(limit=10)
        turns = {i.content: i for i in items if i.kind == "turn"}
        assert turns["just chatting"].importance == 2
        assert turns["spent 5k on lunch"].importance == 4

    asyncio.run(run())


def test_store_assistant_turn_records_role() -> None:
    async def run() -> None:
        llm = StubLLM(scripted=["not json"])
        store = InMemoryMemoryStore(embedding=_embedder())
        extractor = MemoryExtractor(llm, store)
        turn_id = await extractor.store_assistant_turn("Logged it, bro", intent="add_transaction")
        assert turn_id
        items = await store.recent(limit=10)
        turns = [i for i in items if i.kind == "turn"]
        assert len(turns) == 1
        assert turns[0].role == "assistant"
        assert turns[0].content == "Logged it, bro"
        assert turns[0].importance == 2

    asyncio.run(run())
