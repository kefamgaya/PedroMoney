"""LLM-driven memory extraction with 7-day content-hash dedup.

Each turn, the orchestrator can call ``MemoryExtractor.extract_and_store``
on the user message. Two things happen:

1. The raw user message is stored as ``kind="turn"`` so Pedro can recall
   what was actually said. This is the conversation-history layer.
2. The LLM is asked for up to 5 durable facts (preference, goal, habit,
   boundary, finance fact) which are deduped by content hash in a 7-day
   window.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pedro.app.agent.embedding import EmbeddingClient
from pedro.app.agent.llm import LLMClient
from pedro.app.agent.memory_store import (
    DEFAULT_TURN_IMPORTANCE,
    TRANSACTIONAL_TURN_IMPORTANCE,
    TURN_TTL_SECONDS,
    MemoryStore,
)
from pedro.app.logging_config import get_logger

log = get_logger("pedro.memory_extractor")

DEDUP_WINDOW_SECONDS = 7 * 24 * 60 * 60
VALID_KINDS = {"preference", "goal", "habit", "fact", "boundary"}
MAX_MEMORIES_PER_TURN = 5

EXTRACTION_PROMPT = (
    "You extract durable personal facts, preferences, habits, and goals from a single "
    "chat message from the user's finance assistant.\n"
    "Return STRICT JSON only, no prose, no markdown fences.\n"
    "Schema: {\"memories\": [{\"kind\": <one of: preference|goal|habit|fact|boundary>, "
    "\"content\": <short concise sentence>, \"importance\": <1-5 integer>}]}\n"
    "Rules:\n"
    "- Capture anything that would help the assistant remember the user next time: "
    "work schedule, spending patterns, life events, opinions, future plans, "
    "small preferences (\"doesn't drink coffee\"), and finance rules the user lives by.\n"
    "- Specific amounts and one-off receipts are OK if they reveal a pattern "
    "(e.g., \"always spends ~5k on transport daily\", \"lunch budget is 15k\").\n"
    "- Skip anything that targets identity, income, family, religion, or body.\n"
    "- Cap at 5 memories total. If nothing durable, return {\"memories\": []}.\n"
    "- 'content' must be a complete standalone sentence, no quotes inside."
)


_AMOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([kKmM]?)\b")
_TRANSACTIONAL_INTENTS = {
    "add_transaction",
    "create_goal",
    "create_budget",
    "add_recurring_payment",
    "mark_recurring_paid",
    "delete_transaction",
    "delete_goal",
    "delete_recurring_payment",
    "update_settings",
}


class MemoryExtractor:
    def __init__(
        self,
        llm: LLMClient,
        store: MemoryStore,
        *,
        max_memories: int = MAX_MEMORIES_PER_TURN,
        dedup_window_seconds: int = DEDUP_WINDOW_SECONDS,
        chat_id: str = "owner",
    ) -> None:
        self._llm = llm
        self._store = store
        self._max = max_memories
        self._window = dedup_window_seconds
        self._chat_id = chat_id

    async def extract_and_store(
        self,
        text: str,
        *,
        intent: str | None = None,
        source_event_id: str | None = None,
        store_turn: bool = True,
    ) -> dict[str, list[str]]:
        """Store a raw turn + extracted facts. Returns ``{"turn_id", "fact_ids"}``.

        Pass ``store_turn=False`` when the caller already persisted the
        turn (the orchestrator does) to avoid duplicate history entries.
        """
        turn_id = ""
        if store_turn:
            turn_id = await self._store_turn(text, intent=intent, source_event_id=source_event_id)
        fact_ids: list[str] = []
        payload = await self._ask_llm(text)
        if not payload:
            return {"turn_id": turn_id, "fact_ids": fact_ids}
        for mem in payload[: self._max]:
            if not self._is_valid(mem):
                continue
            content = mem["content"].strip()
            if not content:
                continue
            content_hash = EmbeddingClient.hash_content(content)
            try:
                existing = await self._store.find_recent_by_hash(
                    content_hash, within_seconds=self._window
                )
            except Exception as exc:
                log.warning("memory_dedup_check_failed", error=str(exc))
                existing = []
            if existing:
                continue
            try:
                mem_id = await self._store.upsert(
                    kind=mem["kind"],
                    content=content,
                    importance=int(mem["importance"]),
                    source_event_id=source_event_id,
                    chat_id=self._chat_id,
                )
                fact_ids.append(mem_id)
            except Exception as exc:
                log.warning("memory_upsert_failed", error=str(exc))
        return {"turn_id": turn_id, "fact_ids": fact_ids}

    async def store_assistant_turn(
        self, text: str, *, intent: str | None = None, source_event_id: str | None = None
    ) -> str:
        return await self._store_turn(
            text, intent=intent, source_event_id=source_event_id, role="assistant"
        )

    async def _store_turn(
        self,
        text: str,
        *,
        intent: str | None = None,
        source_event_id: str | None = None,
        role: str = "user",
    ) -> str:
        importance = self._importance_for(role=role, text=text, intent=intent)
        expires_at = _iso_in(TURN_TTL_SECONDS)
        try:
            return await self._store.upsert(
                kind="turn",
                content=text,
                importance=importance,
                source_event_id=source_event_id,
                expires_at=expires_at,
                role=role,
                chat_id=self._chat_id,
                intent=intent,
            )
        except Exception as exc:
            log.warning("memory_turn_upsert_failed", error=str(exc))
            return ""

    def _importance_for(self, *, role: str, text: str, intent: str | None) -> int:
        if role == "assistant":
            return DEFAULT_TURN_IMPORTANCE
        if intent in _TRANSACTIONAL_INTENTS:
            return TRANSACTIONAL_TURN_IMPORTANCE
        if _AMOUNT_RE.search(text):
            return TRANSACTIONAL_TURN_IMPORTANCE
        return DEFAULT_TURN_IMPORTANCE

    async def _ask_llm(self, text: str) -> list[dict[str, Any]]:
        messages = [
            {"role": "system", "content": EXTRACTION_PROMPT},
            {"role": "user", "content": f'User message: "{text}"'},
        ]
        try:
            raw = await self._llm.chat(
                messages,
                temperature=0.2,
                max_tokens=500,
                response_format={"type": "json_object"},
            )
        except Exception as exc:
            log.warning("memory_extract_llm_failed", error=str(exc))
            return []
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            start = raw.find("{")
            end = raw.rfind("}")
            if start == -1 or end == -1 or end <= start:
                log.warning("memory_extract_invalid_json", raw=raw[:120])
                return []
            try:
                data = json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                log.warning("memory_extract_invalid_json", raw=raw[:120])
                return []
        mems = data.get("memories")
        if not isinstance(mems, list):
            return []
        return [m for m in mems if isinstance(m, dict)]

    @staticmethod
    def _is_valid(mem: dict[str, Any]) -> bool:
        if mem.get("kind") not in VALID_KINDS:
            return False
        content = mem.get("content")
        if not isinstance(content, str) or not content.strip():
            return False
        try:
            imp = int(mem.get("importance", 0))
        except (TypeError, ValueError):
            return False
        if imp < 1 or imp > 5:
            return False
        return True


def _iso_in(seconds: int) -> str:
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
