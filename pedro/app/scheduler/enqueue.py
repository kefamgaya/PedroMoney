"""Scheduled message enqueue + status transitions.

Thin wrapper over `ScheduledMessagesRepository` that encodes the
scheduled_messages lifecycle: pending → sent | failed.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pedro.app.appwrite.ids import COLLECTION_SCHEDULED_MESSAGES
from pedro.app.appwrite.repositories import ScheduledMessagesRepository

MAX_ATTEMPTS = 3

VALID_STATUSES = {"pending", "sent", "failed", "cancelled"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def enqueue(
    repo: ScheduledMessagesRepository,
    *,
    kind: str,
    payload: dict[str, Any],
    run_at: datetime,
    document_id: str | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "scheduledFor": run_at.astimezone(timezone.utc).isoformat(),
        "status": "pending",
        "kind": kind,
        "payload": _stringify(payload),
        "attempts": 0,
    }
    return await repo.create(data, document_id=document_id)


async def mark_sent(
    repo: ScheduledMessagesRepository, document_id: str
) -> dict[str, Any]:
    return await repo.update(
        document_id,
        {
            "status": "sent",
            "sentAt": _now_iso(),
        },
    )


async def mark_failed(
    repo: ScheduledMessagesRepository,
    document_id: str,
    *,
    error: str,
    requeue: bool = True,
) -> dict[str, Any]:
    existing = await repo.get(document_id)
    attempts = int(existing.get("attempts", 0)) + 1
    patch: dict[str, Any] = {
        "attempts": attempts,
        "error": error[:500],
    }
    if requeue and attempts < MAX_ATTEMPTS:
        patch["status"] = "pending"
        from datetime import timedelta

        delay = timedelta(minutes=2 ** attempts)
        next_run = datetime.now(timezone.utc) + delay
        patch["scheduledFor"] = next_run.isoformat()
    else:
        patch["status"] = "failed"
    return await repo.update(document_id, patch)


async def cancel(repo: ScheduledMessagesRepository, document_id: str) -> dict[str, Any]:
    return await repo.update(document_id, {"status": "cancelled"})


def _stringify(payload: dict[str, Any]) -> str:
    import json

    return json.dumps(payload, default=str)


def parse_payload(doc: dict[str, Any]) -> dict[str, Any]:
    import json

    raw = doc.get("payload")
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


__all__ = [
    "MAX_ATTEMPTS",
    "VALID_STATUSES",
    "enqueue",
    "mark_sent",
    "mark_failed",
    "cancel",
    "parse_payload",
]
