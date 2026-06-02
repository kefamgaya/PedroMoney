"""Telegram update idempotency check.

Telegram re-delivers updates on transient failures. The orchestrator
stores `updateId` on every `conversation_events` row, so a fast lookup
against that collection dedupes retries without needing Redis.
"""

from __future__ import annotations

import inspect

from appwrite.services.databases import Databases

from pedro.app.appwrite.ids import COLLECTION_CONVERSATION_EVENTS
from pedro.app.logging_config import get_logger

log = get_logger("pedro.telegram.idempotency")


async def _call(method, *args, **kwargs):
    result = method(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


async def seen_update(
    databases: Databases,
    *,
    database_id: str,
    update_id: str,
) -> bool:
    """Return True if a conversation_event with this updateId already exists.

    Failures fall open (return False) so legitimate updates are never
    silently dropped if Appwrite is briefly unavailable.
    """
    if not update_id:
        return False
    try:
        result = await _call(
            databases.list_documents,
            database_id=database_id,
            collection_id=COLLECTION_CONVERSATION_EVENTS,
            queries=[f'equal("updateId", "{update_id}")', "limit(1)"],
        )
    except Exception as exc:
        log.warning("idempotency_check_failed", error=str(exc))
        return False
    docs = result.get("documents", result.get("items", []))
    return len(docs) > 0
