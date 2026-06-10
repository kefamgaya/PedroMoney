"""Vector memory backends.

`MemoryStore` is a Protocol so we can swap Qdrant for Appwrite's vector DB
or an in-memory fake for tests. `QdrantMemoryStore` is the production impl.

Two kinds of records live in the same collection:

- ``kind="turn"`` — raw user/assistant messages, scoped by ``chat_id`` and
  tagged with ``role`` + ``intent``. Importance 1–4, default TTL 30 days.
  This is what gives Pedro real conversation memory.
- ``kind="fact"`` — durable extracted facts (preference, goal, habit,
  boundary, finance fact). Long-lived, deduped by content hash.
"""

from __future__ import annotations

import asyncio
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from pedro.app.agent.embedding import EmbeddingClient
from pedro.app.logging_config import get_logger

log = get_logger("pedro.memory_store")


TURN_TTL_SECONDS = 30 * 24 * 60 * 60
DEFAULT_TURN_IMPORTANCE = 2
TRANSACTIONAL_TURN_IMPORTANCE = 4


@dataclass
class MemoryItem:
    id: str
    kind: str
    content: str
    importance: int
    created_at: str
    expires_at: str | None = None
    source_event_id: str | None = None
    role: str | None = None
    chat_id: str | None = None
    intent: str | None = None
    score: float | None = None


class MemoryStore(Protocol):
    async def upsert(
        self,
        *,
        kind: str,
        content: str,
        importance: int,
        source_event_id: str | None = None,
        expires_at: str | None = None,
        role: str | None = None,
        chat_id: str | None = None,
        intent: str | None = None,
    ) -> str: ...

    async def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        kind: str | None = None,
        min_importance: int | None = None,
        chat_id: str | None = None,
    ) -> list[MemoryItem]: ...

    async def recent(
        self, *, limit: int = 10, kind: str | None = None, chat_id: str | None = None
    ) -> list[MemoryItem]: ...

    async def recent_turns(
        self, *, chat_id: str, limit: int = 10
    ) -> list[MemoryItem]: ...

    async def find_recent_by_hash(
        self, content_hash: str, *, within_seconds: int
    ) -> list[MemoryItem]: ...


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso_in(seconds: int) -> str:
    from datetime import timedelta

    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _is_expired(payload: dict[str, Any]) -> bool:
    expires_at = payload.get("expires_at")
    if not expires_at:
        return False
    try:
        ts = datetime.fromisoformat(expires_at.replace("Z", "+00:00")).timestamp()
    except Exception:
        return False
    return ts < datetime.now(timezone.utc).timestamp()


class QdrantMemoryStore:
    # Hard ceiling on points pulled per scroll-based read; keeps a runaway
    # collection from stalling a single recall.
    SCROLL_CAP = 2000
    SCROLL_PAGE = 200

    def __init__(self, client, *, collection_name: str, embedding: EmbeddingClient) -> None:
        self._client = client
        self._collection = collection_name
        self._embedding = embedding

    @property
    def collection_name(self) -> str:
        return self._collection

    async def _scroll_all(self, scroll_filter) -> list:
        """Fetch every matching point (up to SCROLL_CAP), following scroll
        pages. qdrant scroll order is by point id — effectively random for
        uuid4 ids — so callers must sort the full set, never a single page.
        """
        points: list = []
        offset = None
        while len(points) < self.SCROLL_CAP:
            kwargs: dict[str, Any] = {
                "collection_name": self._collection,
                "scroll_filter": scroll_filter,
                "limit": self.SCROLL_PAGE,
                "with_payload": True,
                "with_vectors": False,
            }
            if offset is not None:
                kwargs["offset"] = offset
            page, next_offset = await asyncio.to_thread(self._client.scroll, **kwargs)
            points.extend(page)
            if next_offset is None or not page:
                break
            offset = next_offset
        return points

    def _partition_expired(self, points: list) -> tuple[list, list[str]]:
        live: list = []
        expired_ids: list[str] = []
        for p in points:
            if _is_expired(p.payload or {}):
                expired_ids.append(str(p.id))
            else:
                live.append(p)
        return live, expired_ids

    async def _purge(self, point_ids: list[str]) -> None:
        """Best-effort delete of expired points so the collection doesn't
        grow without bound (expiry is otherwise only filtered on read)."""
        if not point_ids:
            return
        try:
            from qdrant_client.models import PointIdsList

            await asyncio.to_thread(
                self._client.delete,
                collection_name=self._collection,
                points_selector=PointIdsList(points=point_ids),
            )
        except Exception as exc:
            log.warning("memory_purge_failed", error=str(exc))

    async def upsert(
        self,
        *,
        kind: str,
        content: str,
        importance: int,
        source_event_id: str | None = None,
        expires_at: str | None = None,
        role: str | None = None,
        chat_id: str | None = None,
        intent: str | None = None,
    ) -> str:
        from qdrant_client.models import PointStruct

        vector = await self._embedding.embed(content)
        point_id = str(uuid.uuid4())
        payload: dict[str, Any] = {
            "kind": kind,
            "content": content,
            "importance": int(importance),
            "content_hash": EmbeddingClient.hash_content(content),
            "created_at": _now_iso(),
        }
        if source_event_id is not None:
            payload["source_event_id"] = source_event_id
        if expires_at is not None:
            payload["expires_at"] = expires_at
        if role is not None:
            payload["role"] = role
        if chat_id is not None:
            payload["chat_id"] = chat_id
        if intent is not None:
            payload["intent"] = intent
        point = PointStruct(id=point_id, vector=vector, payload=payload)
        await asyncio.to_thread(
            self._client.upsert,
            collection_name=self._collection,
            points=[point],
            wait=True,
        )
        return point_id

    async def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        kind: str | None = None,
        min_importance: int | None = None,
        chat_id: str | None = None,
    ) -> list[MemoryItem]:
        from qdrant_client.models import (
            FieldCondition,
            Filter,
            MatchValue,
            Range,
        )

        vector = await self._embedding.embed(query)
        must: list[FieldCondition] = []
        if kind is not None:
            must.append(FieldCondition(key="kind", match=MatchValue(value=kind)))
        if min_importance is not None:
            must.append(
                FieldCondition(key="importance", range=Range(gte=min_importance))
            )
        if chat_id is not None:
            must.append(FieldCondition(key="chat_id", match=MatchValue(value=chat_id)))
        query_filter = Filter(must=must) if must else None
        hits = await asyncio.to_thread(
            self._client.search,
            collection_name=self._collection,
            query_vector=vector,
            query_filter=query_filter,
            limit=top_k,
            with_payload=True,
        )
        return [self._to_item(h) for h in hits if not _is_expired(h.payload or {})]

    async def recent(
        self, *, limit: int = 10, kind: str | None = None, chat_id: str | None = None
    ) -> list[MemoryItem]:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        must: list[FieldCondition] = []
        if kind is not None:
            must.append(FieldCondition(key="kind", match=MatchValue(value=kind)))
        if chat_id is not None:
            must.append(FieldCondition(key="chat_id", match=MatchValue(value=chat_id)))
        query_filter = Filter(must=must) if must else None
        points = await self._scroll_all(query_filter)
        live, expired_ids = self._partition_expired(points)
        await self._purge(expired_ids)
        live.sort(key=lambda p: p.payload.get("created_at", ""), reverse=True)
        return [self._to_item(p, include_score=False) for p in live[:limit]]

    async def recent_turns(
        self, *, chat_id: str, limit: int = 10
    ) -> list[MemoryItem]:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        query_filter = Filter(
            must=[
                FieldCondition(key="kind", match=MatchValue(value="turn")),
                FieldCondition(key="chat_id", match=MatchValue(value=chat_id)),
            ]
        )
        points = await self._scroll_all(query_filter)
        live, expired_ids = self._partition_expired(points)
        await self._purge(expired_ids)
        live.sort(key=lambda p: p.payload.get("created_at", ""))
        return [self._to_item(p, include_score=False) for p in live[-limit:]]

    async def find_recent_by_hash(
        self, content_hash: str, *, within_seconds: int
    ) -> list[MemoryItem]:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        query_filter = Filter(
            must=[FieldCondition(key="content_hash", match=MatchValue(value=content_hash))]
        )
        points = await self._scroll_all(query_filter)
        cutoff = datetime.now(timezone.utc).timestamp() - within_seconds
        out: list[MemoryItem] = []
        for p in points:
            created_at = p.payload.get("created_at", "")
            try:
                ts = datetime.fromisoformat(created_at.replace("Z", "+00:00")).timestamp()
            except Exception:
                continue
            if ts >= cutoff and not _is_expired(p.payload or {}):
                out.append(self._to_item(p, include_score=False))
        return out

    def _to_item(self, hit, *, include_score: bool = True) -> MemoryItem:
        payload = hit.payload or {}
        return MemoryItem(
            id=str(hit.id),
            kind=payload.get("kind", "fact"),
            content=payload.get("content", ""),
            importance=int(payload.get("importance", 3)),
            created_at=payload.get("created_at", ""),
            expires_at=payload.get("expires_at"),
            source_event_id=payload.get("source_event_id"),
            role=payload.get("role"),
            chat_id=payload.get("chat_id"),
            intent=payload.get("intent"),
            score=float(hit.score) if include_score and getattr(hit, "score", None) is not None else None,
        )


class InMemoryMemoryStore:
    """In-process store for tests. No Qdrant, no embeddings; cosine over stored vectors."""

    def __init__(self, embedding: EmbeddingClient | None = None) -> None:
        self._items: dict[str, MemoryItem] = {}
        self._vectors: dict[str, list[float]] = {}
        self._hash_to_ids: dict[str, set[str]] = {}
        self._embedding = embedding

    async def upsert(
        self,
        *,
        kind: str,
        content: str,
        importance: int,
        source_event_id: str | None = None,
        expires_at: str | None = None,
        role: str | None = None,
        chat_id: str | None = None,
        intent: str | None = None,
    ) -> str:
        item_id = str(uuid.uuid4())
        content_hash = EmbeddingClient.hash_content(content)
        item = MemoryItem(
            id=item_id,
            kind=kind,
            content=content,
            importance=int(importance),
            created_at=_now_iso(),
            expires_at=expires_at,
            source_event_id=source_event_id,
            role=role,
            chat_id=chat_id,
            intent=intent,
        )
        self._items[item_id] = item
        self._hash_to_ids.setdefault(content_hash, set()).add(item_id)
        if self._embedding is not None:
            self._vectors[item_id] = await self._embedding.embed(content)
        else:
            self._vectors[item_id] = [0.0] * 8
        return item_id

    async def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        kind: str | None = None,
        min_importance: int | None = None,
        chat_id: str | None = None,
    ) -> list[MemoryItem]:
        if not self._items:
            return []
        if self._embedding is not None:
            qvec = await self._embedding.embed(query)
        else:
            qvec = [0.0] * 8
        scored: list[tuple[float, MemoryItem]] = []
        for item in self._items.values():
            if _is_expired(_payload(item)):
                continue
            if kind is not None and item.kind != kind:
                continue
            if min_importance is not None and item.importance < min_importance:
                continue
            if chat_id is not None and item.chat_id != chat_id:
                continue
            vec = self._vectors.get(item.id)
            if vec is None:
                continue
            score = _cosine(qvec, vec)
            scored.append((score, item))
        scored.sort(key=lambda t: t[0], reverse=True)
        out: list[MemoryItem] = []
        for score, item in scored[:top_k]:
            out.append(
                MemoryItem(
                    id=item.id,
                    kind=item.kind,
                    content=item.content,
                    importance=item.importance,
                    created_at=item.created_at,
                    expires_at=item.expires_at,
                    source_event_id=item.source_event_id,
                    role=item.role,
                    chat_id=item.chat_id,
                    intent=item.intent,
                    score=score,
                )
            )
        return out

    async def recent(
        self, *, limit: int = 10, kind: str | None = None, chat_id: str | None = None
    ) -> list[MemoryItem]:
        items = [
            i
            for i in self._items.values()
            if (kind is None or i.kind == kind)
            and (chat_id is None or i.chat_id == chat_id)
            and not _is_expired(_payload(i))
        ]
        items.sort(key=lambda i: i.created_at, reverse=True)
        return items[:limit]

    async def recent_turns(
        self, *, chat_id: str, limit: int = 10
    ) -> list[MemoryItem]:
        items = [
            i
            for i in self._items.values()
            if i.kind == "turn"
            and i.chat_id == chat_id
            and not _is_expired(_payload(i))
        ]
        items.sort(key=lambda i: i.created_at)
        return items[-limit:]

    async def find_recent_by_hash(
        self, content_hash: str, *, within_seconds: int
    ) -> list[MemoryItem]:
        ids = self._hash_to_ids.get(content_hash, set())
        cutoff = datetime.now(timezone.utc).timestamp() - within_seconds
        out: list[MemoryItem] = []
        for item_id in ids:
            item = self._items.get(item_id)
            if item is None or _is_expired(_payload(item)):
                continue
            try:
                ts = datetime.fromisoformat(item.created_at.replace("Z", "+00:00")).timestamp()
            except Exception:
                continue
            if ts >= cutoff:
                out.append(item)
        return out


def _payload(item: MemoryItem) -> dict[str, Any]:
    p: dict[str, Any] = {"expires_at": item.expires_at, "created_at": item.created_at}
    return p


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
