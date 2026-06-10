"""Telegram update idempotency.

Telegram re-delivers updates on transient failures. Two layers protect
against double-processing:

- ``seen_update``: fast lookup against ``conversation_events`` (the
  orchestrator stores ``updateId`` on every row).
- ``claim_update``: atomically creates a claim row with a document id
  derived from the update id *before* processing starts. A concurrent
  retry hits the duplicate-id conflict and is dropped, which closes the
  window where the first delivery is still mid-flight (LLM calls take
  seconds; Telegram retries well within that).
"""

from __future__ import annotations

from datetime import datetime, timezone

from appwrite.services.databases import Databases

from pedro.app.appwrite.ids import COLLECTION_CONVERSATION_EVENTS
from pedro.app.appwrite.repositories import _call
from pedro.app.logging_config import get_logger

log = get_logger("pedro.telegram.idempotency")


def claim_document_id(update_id: str) -> str:
    return f"tg{update_id}"[:36]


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
    from appwrite.query import Query

    try:
        result = await _call(
            databases.list_documents,
            database_id=database_id,
            collection_id=COLLECTION_CONVERSATION_EVENTS,
            queries=[Query.equal("updateId", update_id), Query.limit(1)],
        )
    except Exception as exc:
        log.warning("idempotency_check_failed", error=str(exc))
        return False
    docs = result.get("documents", result.get("items", []))
    return len(docs) > 0


async def claim_update(
    databases: Databases,
    *,
    database_id: str,
    update_id: str,
) -> bool:
    """Atomically claim this update. Returns False if already claimed.

    Failures other than a duplicate-id conflict fall open (return True)
    so a flaky Appwrite never drops owner messages.
    """
    if not update_id:
        return True
    try:
        await _call(
            databases.create_document,
            database_id=database_id,
            collection_id=COLLECTION_CONVERSATION_EVENTS,
            document_id=claim_document_id(update_id),
            data={
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "intent": "webhook_claim",
                "updateId": update_id,
            },
        )
        return True
    except Exception as exc:
        if _is_duplicate_error(exc):
            return False
        log.warning("idempotency_claim_failed", error=str(exc))
        return True


def _is_duplicate_error(exc: Exception) -> bool:
    if getattr(exc, "code", None) == 409:
        return True
    return "already exists" in str(exc).lower()
