# Annotations must stay lazy: _BaseRepo defines a method named ``list``,
# which would otherwise shadow the builtin in eager annotation evaluation
# (crashes on Python 3.11 at import).
from __future__ import annotations

import asyncio
import inspect
import json
from datetime import datetime, timezone
from typing import Any

from appwrite.id import ID
from appwrite.services.databases import Databases

import pedro.app.appwrite.compat  # noqa: F401  — applies SDK parse-response patch

from pedro.app.appwrite.ids import (
    COLLECTION_ACCOUNTS,
    COLLECTION_AUDIT_LOGS,
    COLLECTION_BUDGETS,
    COLLECTION_CATEGORIES,
    COLLECTION_CONVERSATION_EVENTS,
    COLLECTION_CORRECTION_RULES,
    COLLECTION_EXPENSES,
    COLLECTION_GOALS,
    COLLECTION_INCOME,
    COLLECTION_MEMORIES,
    COLLECTION_OWNER_PROFILE,
    COLLECTION_RECURRING_PAYMENTS,
    COLLECTION_SCHEDULED_MESSAGES,
    COLLECTION_SETTINGS,
    COLLECTION_TRANSACTIONS,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _call(method, *args: Any, **kwargs: Any) -> Any:
    """Call an Appwrite SDK method without blocking the event loop.

    The SDK has gone back and forth between sync and async across
    versions; async methods are awaited directly, sync ones are run in
    a worker thread so HTTP round trips don't stall the loop.
    """
    if inspect.iscoroutinefunction(method):
        return await method(*args, **kwargs)
    result = await asyncio.to_thread(method, *args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


def _extract_docs(result: Any) -> list[dict[str, Any]]:
    """Pull the documents list out of a list_documents result."""
    if result is None:
        return []
    if isinstance(result, dict):
        docs = result.get("documents")
        if docs is None:
            docs = result.get("items")
        return list(docs or [])
    docs = getattr(result, "documents", None)
    if docs is None:
        docs = getattr(result, "items", None)
    return list(docs or [])


def _to_dict(doc: Any) -> dict[str, Any]:
    if doc is None:
        return {}
    if isinstance(doc, dict):
        data = doc.get("data")
        if isinstance(data, dict):
            return {**doc, **data}
        return doc
    for method in ("to_dict", "model_dump", "dict"):
        fn = getattr(doc, method, None)
        if callable(fn):
            try:
                result = fn()
                if isinstance(result, dict):
                    data = result.get("data")
                    if isinstance(data, dict):
                        return {**result, **data}
                    return result
            except Exception:
                pass
    return {}


class _BaseRepo:
    collection_id: str = ""

    def __init__(self, databases: Databases, database_id: str) -> None:
        self._db = databases
        self._db_id = database_id

    async def create(
        self, data: dict[str, Any], *, document_id: str | None = None
    ) -> dict[str, Any]:
        result = await _call(
            self._db.create_document,
            database_id=self._db_id,
            collection_id=self.collection_id,
            document_id=document_id or ID.unique(),
            data=data,
        )
        return _to_dict(result)

    async def get(self, document_id: str) -> dict[str, Any]:
        result = await _call(
            self._db.get_document,
            database_id=self._db_id,
            collection_id=self.collection_id,
            document_id=document_id,
        )
        return _to_dict(result)

    async def list(self, queries: list | None = None) -> list[dict[str, Any]]:
        result = await _call(
            self._db.list_documents,
            database_id=self._db_id,
            collection_id=self.collection_id,
            queries=queries or [],
        )
        return [_to_dict(d) for d in _extract_docs(result)]

    # Appwrite returns at most 25 documents unless an explicit limit is
    # given, and caps each page anyway — anything that aggregates money
    # must paginate or the math silently truncates.
    PAGE_SIZE = 100

    async def list_all(self, queries: list | None = None) -> list[dict[str, Any]]:
        from appwrite.query import Query

        base = list(queries or [])
        out: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        cursor: str | None = None
        while True:
            page_queries = [*base, Query.limit(self.PAGE_SIZE)]
            if cursor is not None:
                page_queries.append(Query.cursor_after(cursor))
            result = await _call(
                self._db.list_documents,
                database_id=self._db_id,
                collection_id=self.collection_id,
                queries=page_queries,
            )
            docs = [_to_dict(d) for d in _extract_docs(result)]
            new_docs = [d for d in docs if d.get("$id") not in seen_ids]
            for d in new_docs:
                doc_id = d.get("$id")
                if doc_id is not None:
                    seen_ids.add(doc_id)
            out.extend(new_docs)
            if len(docs) < self.PAGE_SIZE or not new_docs:
                break
            last_id = docs[-1].get("$id")
            if not last_id:
                break
            cursor = last_id
        return out

    async def update(self, document_id: str, data: dict[str, Any]) -> dict[str, Any]:
        result = await _call(
            self._db.update_document,
            database_id=self._db_id,
            collection_id=self.collection_id,
            document_id=document_id,
            data=data,
        )
        return _to_dict(result)

    async def delete(self, document_id: str) -> None:
        await _call(
            self._db.delete_document,
            database_id=self._db_id,
            collection_id=self.collection_id,
            document_id=document_id,
        )


class OwnerProfileRepository(_BaseRepo):
    collection_id = COLLECTION_OWNER_PROFILE

    async def get_by_chat_id(self, chat_id: str) -> dict[str, Any] | None:
        from appwrite.query import Query

        result = await _call(
            self._db.list_documents,
            database_id=self._db_id,
            collection_id=self.collection_id,
            queries=[Query.equal("telegramChatId", chat_id)],
        )
        docs = _extract_docs(result)
        return _to_dict(docs[0]) if docs else None

    async def get_or_create(self, defaults: dict[str, Any]) -> dict[str, Any]:
        chat_id = defaults.get("telegramChatId")
        if chat_id:
            existing = await self.get_by_chat_id(chat_id)
            if existing:
                return existing
        data = {**defaults, "createdAt": _now(), "updatedAt": _now()}
        return await self.create(data)


class SettingsRepository(_BaseRepo):
    collection_id = COLLECTION_SETTINGS

    async def get_default(self) -> dict[str, Any] | None:
        from appwrite.query import Query

        result = await _call(
            self._db.list_documents,
            database_id=self._db_id,
            collection_id=self.collection_id,
            queries=[Query.equal("key", "default")],
        )
        docs = _extract_docs(result)
        return _to_dict(docs[0]) if docs else None

    async def upsert_default(self, data: dict[str, Any]) -> dict[str, Any]:
        existing = await self.get_default()
        if existing:
            return await self.update(existing["$id"], data)
        return await self.create({"key": "default", **data})


class TransactionsRepository(_BaseRepo):
    collection_id = COLLECTION_TRANSACTIONS

    async def list_in_range(
        self, start_iso: str, end_iso: str
    ) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(
            queries=[
                Query.greater_than_equal("date", start_iso),
                Query.less_than_equal("date", end_iso),
                Query.order_desc("date"),
            ]
        )

    async def list_by_category(
        self, category_id: str, start_iso: str, end_iso: str
    ) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(
            queries=[
                Query.equal("categoryId", category_id),
                Query.greater_than_equal("date", start_iso),
                Query.less_than_equal("date", end_iso),
                Query.order_desc("date"),
            ]
        )

    async def list_recent(self, *, limit: int = 20, tx_type: str | None = None) -> list[dict[str, Any]]:
        from appwrite.query import Query

        queries: list[Any] = [Query.order_desc("date"), Query.limit(limit)]
        if tx_type is not None:
            queries.insert(0, Query.equal("type", tx_type))
        return await self.list(queries=queries)

    async def list_until(self, end_iso: str) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(
            queries=[
                Query.less_than_equal("date", end_iso),
                Query.order_desc("date"),
            ]
        )

    async def list_all_transactions(self) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(queries=[Query.order_desc("date")])


class ExpensesRepository(_BaseRepo):
    collection_id = COLLECTION_EXPENSES


class IncomeRepository(_BaseRepo):
    collection_id = COLLECTION_INCOME


class AccountsRepository(_BaseRepo):
    collection_id = COLLECTION_ACCOUNTS

    async def list_active(self) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(queries=[Query.equal("status", "active")])

    async def get_default(self) -> dict[str, Any] | None:
        from appwrite.query import Query

        result = await _call(
            self._db.list_documents,
            database_id=self._db_id,
            collection_id=self.collection_id,
            queries=[Query.equal("isDefault", True), Query.limit(1)],
        )
        docs = _extract_docs(result)
        return _to_dict(docs[0]) if docs else None

    async def find_by_name(self, name: str) -> dict[str, Any] | None:
        from appwrite.query import Query

        result = await _call(
            self._db.list_documents,
            database_id=self._db_id,
            collection_id=self.collection_id,
            queries=[Query.equal("name", name), Query.limit(1)],
        )
        docs = _extract_docs(result)
        return _to_dict(docs[0]) if docs else None


class CorrectionRulesRepository(_BaseRepo):
    collection_id = COLLECTION_CORRECTION_RULES

    async def find_by_merchant(self, merchant: str, *, tx_type: str | None = None) -> dict[str, Any] | None:
        from appwrite.query import Query

        queries: list[Any] = [Query.equal("merchant", merchant), Query.limit(5)]
        if tx_type is not None:
            queries.insert(0, Query.equal("txType", tx_type))
        result = await _call(
            self._db.list_documents,
            database_id=self._db_id,
            collection_id=self.collection_id,
            queries=queries,
        )
        docs = [_to_dict(d) for d in _extract_docs(result)]
        if not docs:
            return None
        docs.sort(key=lambda d: int(d.get("hitCount", 0)), reverse=True)
        return docs[0]


class CategoriesRepository(_BaseRepo):
    collection_id = COLLECTION_CATEGORIES

    async def get_by_slug(self, slug: str) -> dict[str, Any] | None:
        from appwrite.query import Query

        result = await _call(
            self._db.list_documents,
            database_id=self._db_id,
            collection_id=self.collection_id,
            queries=[Query.equal("slug", slug)],
        )
        docs = _extract_docs(result)
        return _to_dict(docs[0]) if docs else None


class BudgetsRepository(_BaseRepo):
    collection_id = COLLECTION_BUDGETS

    async def list_active(self) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(queries=[Query.equal("status", "active")])


class GoalsRepository(_BaseRepo):
    collection_id = COLLECTION_GOALS

    async def list_active(self) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(queries=[Query.equal("status", "active")])


class RecurringPaymentsRepository(_BaseRepo):
    collection_id = COLLECTION_RECURRING_PAYMENTS

    async def list_active(self) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(queries=[Query.equal("status", "active")])

    async def list_due(self, now_iso: str) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(
            queries=[
                Query.equal("status", "active"),
                Query.less_than_equal("nextDueDate", now_iso),
                Query.order_asc("nextDueDate"),
            ]
        )


class MemoriesRepository(_BaseRepo):
    collection_id = COLLECTION_MEMORIES

    async def top_recent(self, limit: int = 10) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list(
            queries=[Query.order_desc("importance"), Query.limit(limit)]
        )


class ConversationEventsRepository(_BaseRepo):
    collection_id = COLLECTION_CONVERSATION_EVENTS


class ScheduledMessagesRepository(_BaseRepo):
    collection_id = COLLECTION_SCHEDULED_MESSAGES

    async def list_due(self, now_iso: str) -> list[dict[str, Any]]:
        from appwrite.query import Query

        return await self.list_all(
            queries=[
                Query.equal("status", "pending"),
                Query.less_than_equal("scheduledFor", now_iso),
                Query.order_asc("scheduledFor"),
            ]
        )


async def write_audit_log(
    databases: Databases,
    database_id: str,
    *,
    entity_type: str,
    entity_id: str,
    action: str,
    changes: dict[str, Any] | None = None,
    actor: str = "pedro-bot",
) -> dict[str, Any]:
    result = await _call(
        databases.create_document,
        database_id=database_id,
        collection_id=COLLECTION_AUDIT_LOGS,
        document_id=ID.unique(),
        data={
            "entityType": entity_type,
            "entityId": entity_id,
            "action": action,
            "changes": json.dumps(changes or {}),
            "actor": actor,
            "createdAt": _now(),
        },
    )
    return _to_dict(result)
