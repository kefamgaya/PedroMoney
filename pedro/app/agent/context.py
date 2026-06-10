from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from pedro.app.appwrite.repositories import (
    ConversationEventsRepository,
    MemoriesRepository,
)

if TYPE_CHECKING:
    from pedro.app.agent.embedding import EmbeddingClient
    from pedro.app.agent.memory_store import MemoryStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class AgentContext:
    owner: dict | None = None
    settings: dict = field(default_factory=dict)
    active_budgets: list[dict] = field(default_factory=list)
    active_goals: list[dict] = field(default_factory=list)
    recent_memories: list[dict] = field(default_factory=list)
    recent_turns: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "owner": self.owner,
            "settings": self.settings,
            "active_budgets": self.active_budgets,
            "active_goals": self.active_goals,
            "recent_memories": self.recent_memories,
            "recent_turns": self.recent_turns,
        }


class ContextLoader:
    def __init__(
        self,
        owner_repo,
        settings_repo,
        budgets_service,
        goals_service,
        memories_repo: MemoriesRepository,
        memory: "Memory | None" = None,
        chat_id: str = "owner",
    ) -> None:
        self._owner_repo = owner_repo
        self._settings_repo = settings_repo
        self._budgets_service = budgets_service
        self._goals_service = goals_service
        self._memories_repo = memories_repo
        self._memory = memory
        self._chat_id = chat_id

    async def load(self) -> AgentContext:
        owner = None
        try:
            owner = await self._owner_repo.get_or_create(
                {
                    "telegramChatId": self._chat_id,
                    "telegramUserId": self._chat_id,
                }
            )
        except Exception:
            owner = None
        settings = await self._settings_repo.get_default() or {}
        try:
            budget_statuses = await self._budgets_service.get_statuses_for_active()
        except Exception:
            budget_statuses = []
        try:
            goal_statuses = await self._goals_service.get_statuses_for_active()
        except Exception:
            goal_statuses = []
        try:
            memories = await self._memories_repo.top_recent(limit=5)
        except Exception:
            memories = []
        recent_turns: list[dict] = []
        if self._memory is not None:
            try:
                recent_turns = await self._memory.recent_turns(
                    chat_id=self._chat_id, limit=10
                )
            except Exception:
                recent_turns = []
        return AgentContext(
            owner=owner,
            settings=settings,
            active_budgets=budget_statuses,
            active_goals=goal_statuses,
            recent_memories=memories,
            recent_turns=recent_turns,
        )


class Memory:
    """High-level memory facade used by the orchestrator.

    Three responsibilities:

    - ``add_turn`` / ``store_assistant_turn``: persist raw conversation
      turns to the vector store so Pedro can recall what was said.
    - ``recall``: semantic search over durable facts, scoped to the
      current chat. Returns ranked facts with score.
    - ``recent_turns``: chronological list of recent user/assistant
      messages in this chat, oldest first.
    """

    def __init__(
        self,
        repo: MemoriesRepository | None = None,
        *,
        store: "MemoryStore | None" = None,
        min_importance: int = 2,
        chat_id: str = "owner",
    ) -> None:
        self._repo = repo
        self._store = store
        self._min_importance = min_importance
        self._chat_id = chat_id

    @property
    def chat_id(self) -> str:
        return self._chat_id

    async def recent_turns(
        self, *, chat_id: str | None = None, limit: int = 10
    ) -> list[dict]:
        cid = chat_id or self._chat_id
        if self._store is None:
            return []
        try:
            items = await self._store.recent_turns(chat_id=cid, limit=limit)
        except Exception:
            return []
        return [
            {
                "id": it.id,
                "role": it.role,
                "content": it.content,
                "intent": it.intent,
                "importance": it.importance,
                "created_at": it.created_at,
            }
            for it in items
        ]

    async def recall(
        self,
        query: str,
        *,
        chat_id: str | None = None,
        top_k: int = 5,
        kind: str | None = None,
    ) -> list[dict]:
        cid = chat_id or self._chat_id
        if self._store is not None:
            try:
                items = await self._store.search(
                    query,
                    top_k=top_k,
                    kind=kind,
                    min_importance=self._min_importance,
                    chat_id=cid,
                )
            except Exception:
                items = []
            if items:
                return [
                    {
                        "id": it.id,
                        "kind": it.kind,
                        "content": it.content,
                        "importance": it.importance,
                        "score": it.score,
                    }
                    for it in items
                ]
            try:
                recent = await self._store.recent(
                    limit=top_k, kind=kind, chat_id=cid
                )
            except Exception:
                recent = []
            return [
                {
                    "id": it.id,
                    "kind": it.kind,
                    "content": it.content,
                    "importance": it.importance,
                    "score": None,
                }
                for it in recent
            ]
        if self._repo is None:
            return []
        return await self._repo.top_recent(limit=top_k)

    async def retrieve(self, query: str, limit: int = 5) -> list[dict]:
        return await self.recall(query, top_k=limit)

    async def add_turn(
        self,
        text: str,
        *,
        role: str = "user",
        intent: str | None = None,
        chat_id: str | None = None,
        source_event_id: str | None = None,
        importance: int | None = None,
    ) -> str:
        cid = chat_id or self._chat_id
        if importance is None:
            importance = 4 if intent in {
                "add_transaction",
                "create_goal",
                "add_recurring_payment",
                "mark_recurring_paid",
            } else 2
        if self._store is not None:
            from datetime import timedelta

            expires_at = (
                datetime.now(timezone.utc) + timedelta(days=30)
            ).isoformat()
            try:
                return await self._store.upsert(
                    kind="turn",
                    content=text,
                    importance=importance,
                    source_event_id=source_event_id,
                    expires_at=expires_at,
                    role=role,
                    chat_id=cid,
                    intent=intent,
                )
            except Exception:
                return ""
        if self._repo is None:
            return ""
        data = {
            "kind": "turn",
            "content": text,
            "role": role,
            "intent": intent or "",
            "importance": importance,
            "createdAt": _now(),
        }
        if source_event_id is not None:
            data["sourceEventId"] = source_event_id
        try:
            doc = await self._repo.create(data)
            return doc.get("$id", "")
        except Exception:
            return ""

    async def write(
        self,
        *,
        kind: str,
        content: str,
        importance: int = 3,
        source_event_id: str | None = None,
        expires_at: str | None = None,
    ) -> dict:
        if self._store is not None:
            mem_id = await self._store.upsert(
                kind=kind,
                content=content,
                importance=importance,
                source_event_id=source_event_id,
                expires_at=expires_at,
                chat_id=self._chat_id,
            )
            if self._repo is not None:
                # Durable backup in Appwrite — the vector store can be
                # rebuilt/wiped without losing explicitly remembered facts.
                try:
                    await self._repo.create(
                        {
                            "kind": kind,
                            "content": content,
                            "importance": importance,
                            "createdAt": _now(),
                        }
                    )
                except Exception:
                    pass
            return {
                "$id": mem_id,
                "kind": kind,
                "content": content,
                "importance": importance,
                "createdAt": _now(),
            }
        if self._repo is None:
            raise RuntimeError("Memory has neither store nor repo configured")
        data = {
            "kind": kind,
            "content": content,
            "importance": importance,
            "createdAt": _now(),
        }
        if source_event_id is not None:
            data["sourceEventId"] = source_event_id
        if expires_at is not None:
            data["expiresAt"] = expires_at
        return await self._repo.create(data)


class EventLogger:
    def __init__(self, repo: ConversationEventsRepository) -> None:
        self._repo = repo

    async def log(
        self,
        *,
        intent: str,
        user_message: str,
        assistant_message: str,
        tool_calls: list[dict] | None = None,
        update_id: str | None = None,
    ) -> dict:
        import json

        data = {
            "createdAt": _now(),
            "intent": intent,
            "userMessage": user_message,
            "assistantMessage": assistant_message,
            "toolCalls": json.dumps(tool_calls or []),
        }
        if update_id is not None:
            data["updateId"] = update_id
            # The webhook creates a claim row with a deterministic id
            # before processing; fill it in rather than adding a second
            # row for the same update.
            from pedro.app.telegram.idempotency import claim_document_id

            try:
                return await self._repo.update(claim_document_id(update_id), data)
            except Exception:
                pass
        return await self._repo.create(data)
