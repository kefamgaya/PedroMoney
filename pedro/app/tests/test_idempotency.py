"""Tests for Telegram update idempotency."""

from __future__ import annotations

import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import asyncio

from pedro.app.appwrite.ids import COLLECTION_CONVERSATION_EVENTS
from pedro.app.telegram.idempotency import seen_update
from pedro.app.tests.stubs import StubDatabases


def test_seen_update_returns_true_when_present() -> None:
    async def run() -> None:
        db = StubDatabases()
        await db.create_document(
            database_id="pedro_prod",
            collection_id=COLLECTION_CONVERSATION_EVENTS,
            document_id="evt-1",
            data={"updateId": "u-42", "intent": "add_transaction"},
        )
        ok = await seen_update(
            db, database_id="pedro_prod", update_id="u-42"
        )
        assert ok is True

    asyncio.run(run())


def test_seen_update_returns_false_when_absent() -> None:
    async def run() -> None:
        db = StubDatabases()
        ok = await seen_update(
            db, database_id="pedro_prod", update_id="u-404"
        )
        assert ok is False

    asyncio.run(run())


def test_seen_update_returns_false_for_empty_update_id() -> None:
    async def run() -> None:
        db = StubDatabases()
        ok = await seen_update(db, database_id="pedro_prod", update_id="")
        assert ok is False

    asyncio.run(run())


def test_seen_update_fails_open_on_exception() -> None:
    async def run() -> None:
        class _BoomDB:
            async def list_documents(self, **_kwargs):
                raise RuntimeError("appwrite 502")

        ok = await seen_update(  # type: ignore[arg-type]
            _BoomDB(), database_id="pedro_prod", update_id="u-1"
        )
        assert ok is False

    asyncio.run(run())


def test_seen_update_handles_sync_sdk_shape() -> None:
    async def run() -> None:
        class _SyncDB:
            def list_documents(self, **_kwargs):
                return {"documents": [{"updateId": "u-42"}], "total": 1}

        ok = await seen_update(  # type: ignore[arg-type]
            _SyncDB(), database_id="pedro_prod", update_id="u-42"
        )
        assert ok is True

    asyncio.run(run())
