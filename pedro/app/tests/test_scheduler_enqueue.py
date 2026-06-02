"""Tests for enqueue / status transitions over the scheduled_messages repo."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import asyncio

from pedro.app.appwrite.ids import COLLECTION_SCHEDULED_MESSAGES
from pedro.app.appwrite.repositories import ScheduledMessagesRepository
from pedro.app.scheduler.enqueue import (
    MAX_ATTEMPTS,
    cancel,
    enqueue,
    mark_failed,
    mark_sent,
    parse_payload,
)
from pedro.app.tests.stubs import StubDatabases


def _repo() -> ScheduledMessagesRepository:
    return ScheduledMessagesRepository(StubDatabases(), "pedro_prod")


def test_enqueue_writes_pending_row() -> None:
    async def run() -> None:
        repo = _repo()
        run_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        doc = await enqueue(
            repo, kind="greeting", payload={"tone": "bestie"}, run_at=run_at
        )
        assert doc["$collectionId"] == COLLECTION_SCHEDULED_MESSAGES
        assert doc["status"] == "pending"
        assert doc["kind"] == "greeting"
        assert doc["attempts"] == 0
        assert parse_payload(doc) == {"tone": "bestie"}

    asyncio.run(run())


def test_mark_sent_sets_status_and_timestamp() -> None:
    async def run() -> None:
        repo = _repo()
        doc = await enqueue(
            repo, kind="midday_check", payload={}, run_at=datetime.now(timezone.utc)
        )
        updated = await mark_sent(repo, doc["$id"])
        assert updated["status"] == "sent"
        assert updated["sentAt"]

    asyncio.run(run())


def test_mark_failed_under_max_attempts_requeues() -> None:
    async def run() -> None:
        repo = _repo()
        original_run_at = datetime.now(timezone.utc) + timedelta(seconds=10)
        doc = await enqueue(
            repo,
            kind="threshold_warning",
            payload={},
            run_at=original_run_at,
        )
        original_scheduled = doc["scheduledFor"]
        updated = await mark_failed(repo, doc["$id"], error="net blip", requeue=True)
        assert updated["status"] == "pending"
        assert updated["attempts"] == 1
        assert "net blip" in updated["error"]
        assert updated["scheduledFor"] >= original_scheduled

    asyncio.run(run())


def test_mark_failed_at_max_attempts_marks_failed() -> None:
    async def run() -> None:
        repo = _repo()
        doc = await enqueue(
            repo, kind="threshold_warning", payload={}, run_at=datetime.now(timezone.utc)
        )
        for _ in range(MAX_ATTEMPTS):
            await mark_failed(repo, doc["$id"], error="still down", requeue=True)
        final = await mark_failed(repo, doc["$id"], error="dead", requeue=True)
        assert final["status"] == "failed"
        assert final["attempts"] >= MAX_ATTEMPTS

    asyncio.run(run())


def test_mark_failed_requeue_false_marks_failed_immediately() -> None:
    async def run() -> None:
        repo = _repo()
        doc = await enqueue(
            repo, kind="greeting", payload={}, run_at=datetime.now(timezone.utc)
        )
        updated = await mark_failed(repo, doc["$id"], error="bad payload", requeue=False)
        assert updated["status"] == "failed"
        assert updated["attempts"] == 1

    asyncio.run(run())


def test_cancel_marks_cancelled() -> None:
    async def run() -> None:
        repo = _repo()
        doc = await enqueue(
            repo, kind="random_bestie", payload={}, run_at=datetime.now(timezone.utc)
        )
        updated = await cancel(repo, doc["$id"])
        assert updated["status"] == "cancelled"

    asyncio.run(run())


def test_parse_payload_handles_already_dict() -> None:
    assert parse_payload({"payload": {"a": 1}}) == {"a": 1}


def test_parse_payload_handles_invalid_json() -> None:
    assert parse_payload({"payload": "not json"}) == {}


def test_parse_payload_handles_empty() -> None:
    assert parse_payload({}) == {}
    assert parse_payload({"payload": ""}) == {}


def test_mark_failed_truncates_long_error() -> None:
    async def run() -> None:
        repo = _repo()
        doc = await enqueue(
            repo, kind="greeting", payload={}, run_at=datetime.now(timezone.utc)
        )
        long_err = "x" * 2000
        updated = await mark_failed(repo, doc["$id"], error=long_err, requeue=False)
        assert len(updated["error"]) <= 500

    asyncio.run(run())
