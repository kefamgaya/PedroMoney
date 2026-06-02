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

    def to_dict(self) -> dict:
        return {
            "owner": self.owner,
            "settings": self.settings,
            "active_budgets": self.active_budgets,
            "active_goals": self.active_goals,
            "recent_memories": self.recent_memories,
        }


class ContextLoader:
    def __init__(
        self,
        owner_repo,
        settings_repo,
        budgets_service,
        goals_service,
        memories_repo: MemoriesRepository,
    ) -> None:
        self._owner_repo = owner_repo
        self._settings_repo = settings_repo
        self._budgets_service = budgets_service
        self._goals_service = goals_service
        self._memories_repo = memories_repo

    async def load(self) -> AgentContext:
        owner = None
        try:
            owner = await self._owner_repo.get_or_create({"telegramChatId": "default"})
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
        return AgentContext(
            owner=owner,
            settings=settings,
            active_budgets=budget_statuses,
            active_goals=goal_statuses,
            recent_memories=memories,
        )


class Memory:
    def __init__(
        self,
        repo: MemoriesRepository | None = None,
        *,
        store: "MemoryStore | None" = None,
        min_importance: int = 2,
    ) -> None:
        self._repo = repo
        self._store = store
        self._min_importance = min_importance

    async def retrieve(self, query: str, limit: int = 5) -> list[dict]:
        if self._store is not None:
            try:
                items = await self._store.search(
                    query, top_k=limit, min_importance=self._min_importance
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
                recent = await self._store.recent(limit=limit)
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
        return await self._repo.top_recent(limit=limit)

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
            )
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
        return await self._repo.create(data)
