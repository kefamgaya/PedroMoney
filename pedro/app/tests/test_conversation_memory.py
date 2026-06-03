"""Tests for the tiered conversation memory: raw turns + extracted facts.

These cover the new ``Memory.add_turn`` and ``Memory.recent_turns`` surface
that gives Pedro real conversation history.
"""

from __future__ import annotations

import asyncio
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.context import Memory
from pedro.app.agent.embedding import EmbeddingClient
from pedro.app.agent.llm import StubLLM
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


def test_add_turn_stores_user_message_with_default_importance() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        mem = Memory(store=store, chat_id="owner")
        turn_id = await mem.add_turn("yo bro, what's my budget?")
        assert turn_id
        items = await store.recent(limit=5)
        assert len(items) == 1
        assert items[0].kind == "turn"
        assert items[0].role == "user"
        assert items[0].content == "yo bro, what's my budget?"
        assert items[0].chat_id == "owner"
        assert items[0].importance == 2

    asyncio.run(run())


def test_add_turn_boosts_importance_for_transactional_intent() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        mem = Memory(store=store, chat_id="owner")
        await mem.add_turn("spent 5k on lunch", intent="add_transaction")
        items = await store.recent(limit=5)
        assert items[0].importance == 4
        assert items[0].intent == "add_transaction"

    asyncio.run(run())


def test_recent_turns_returns_chronological_history() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        mem = Memory(store=store, chat_id="owner")
        await mem.add_turn("first user", role="user", intent="bestie_chat")
        await mem.add_turn("first reply", role="assistant", intent="bestie_chat")
        await mem.add_turn("second user", role="user", intent="add_transaction")
        await mem.add_turn("second reply", role="assistant", intent="add_transaction")

        turns = await mem.recent_turns(limit=10)
        assert [t["role"] for t in turns] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        assert [t["content"] for t in turns] == [
            "first user",
            "first reply",
            "second user",
            "second reply",
        ]

    asyncio.run(run())


def test_recent_turns_scoped_to_chat_id() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        mem_owner = Memory(store=store, chat_id="owner")
        mem_other = Memory(store=store, chat_id="other_chat")
        await mem_owner.add_turn("owner only")
        await mem_other.add_turn("other chat message")

        owner_turns = await mem_owner.recent_turns(limit=10)
        other_turns = await mem_other.recent_turns(limit=10)

        assert {t["content"] for t in owner_turns} == {"owner only"}
        assert {t["content"] for t in other_turns} == {"other chat message"}

    asyncio.run(run())


def test_recent_turns_excludes_expired() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        mem = Memory(store=store, chat_id="owner")

        await mem.add_turn("fresh", role="user")
        await store.upsert(
            kind="turn",
            content="old",
            importance=2,
            role="user",
            chat_id="owner",
            intent=None,
            expires_at="2000-01-01T00:00:00+00:00",
        )

        turns = await mem.recent_turns(limit=10)
        assert {t["content"] for t in turns} == {"fresh"}

    asyncio.run(run())


def test_recent_turns_respects_limit() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        mem = Memory(store=store, chat_id="owner")
        for i in range(7):
            await mem.add_turn(f"turn {i}", role="user")

        turns = await mem.recent_turns(limit=3)
        assert len(turns) == 3
        assert [t["content"] for t in turns] == ["turn 4", "turn 5", "turn 6"]

    asyncio.run(run())


def test_recall_finds_matching_fact_by_chat_id() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        await store.upsert(
            kind="preference",
            content="loves pour-over",
            importance=5,
            chat_id="owner",
        )
        await store.upsert(
            kind="preference",
            content="loves espresso",
            importance=5,
            chat_id="other_chat",
        )
        mem = Memory(store=store, chat_id="owner", min_importance=2)
        out = await mem.recall("coffee", top_k=5)
        contents = {o["content"] for o in out}
        assert "loves pour-over" in contents
        assert "loves espresso" not in contents

    asyncio.run(run())


def test_recall_falls_back_to_recent_when_search_empty() -> None:
    async def run() -> None:
        store = InMemoryMemoryStore(embedding=_embedder())
        await store.upsert(
            kind="preference",
            content="a",
            importance=1,
            chat_id="owner",
        )
        await store.upsert(
            kind="preference",
            content="b",
            importance=2,
            chat_id="owner",
        )
        mem = Memory(store=store, chat_id="owner", min_importance=5)
        out = await mem.recall("anything", top_k=5)
        assert {o["content"] for o in out} == {"a", "b"}
        assert all(o["score"] is None for o in out)

    asyncio.run(run())


def test_orchestrator_stores_user_and_assistant_turns() -> None:
    async def run() -> None:
        from pedro.app.agent.context import AgentContext, EventLogger
        from pedro.app.agent.orchestrator import Orchestrator
        from pedro.app.agent.tool_router import ToolRouter
        from pedro.app.agent.tools import build_default_registry
        from pedro.app.appwrite.repositories import (
            ConversationEventsRepository,
        )
        from pedro.app.tests.stubs import StubDatabases

        db = StubDatabases()
        events_repo = ConversationEventsRepository(db, "pedro_prod")
        store = InMemoryMemoryStore(embedding=_embedder())

        class _StubContext:
            async def load(self) -> AgentContext:
                return AgentContext(settings={}, active_budgets=[], active_goals=[])

        registry = build_default_registry(
            transactions_service=None,
            budgets_service=None,
            goals_service=None,
            settings_service=None,
            report_service=None,
        )
        llm = StubLLM(scripted=[
            '{"tool": null, "args": null, "reason": "just chat"}',
            '{"tool": null, "args": null, "reason": "just chat"}',
            '{"tool": null, "args": null, "reason": "just chat"}',
            '{"tool": null, "args": null, "reason": "just chat"}',
        ])
        router = ToolRouter(llm, registry, live_data_provider=None)
        orch = Orchestrator(
            context_loader=_StubContext(),  # type: ignore[arg-type]
            tools=registry,
            memory=Memory(store=store, chat_id="owner"),
            event_logger=EventLogger(events_repo),
            router=router,
            llm=None,
            memory_extractor=None,
        )
        await orch.handle("yo, what's up?")
        await orch.handle("thanks bro")

        items = await store.recent(limit=20)
        turns = sorted(
            (i for i in items if i.kind == "turn"),
            key=lambda i: i.created_at,
        )
        assert any(t.role == "user" and t.content == "yo, what's up?" for t in turns)
        assert any(t.role == "assistant" for t in turns)
        assert any(t.role == "user" and t.content == "thanks bro" for t in turns)

    asyncio.run(run())
