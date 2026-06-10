"""Tests for the proactive plan runner + scheduler engine integration."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import asyncio
from zoneinfo import ZoneInfo

from pedro.app.appwrite.ids import (
    COLLECTION_BUDGETS,
    COLLECTION_CONVERSATION_EVENTS,
    COLLECTION_GOALS,
    COLLECTION_MEMORIES,
    COLLECTION_OWNER_PROFILE,
    COLLECTION_SCHEDULED_MESSAGES,
    COLLECTION_SETTINGS,
    COLLECTION_TRANSACTIONS,
)
from pedro.app.appwrite.repositories import (
    BudgetsRepository,
    CategoriesRepository,
    ConversationEventsRepository,
    GoalsRepository,
    MemoriesRepository,
    OwnerProfileRepository,
    ScheduledMessagesRepository,
    SettingsRepository,
    TransactionsRepository,
)
from pedro.app.finance.budgets import BudgetsService
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.goals import GoalsService
from pedro.app.scheduler.dispatcher import MessageDispatcher
from pedro.app.scheduler.engine import SchedulerEngine
from pedro.app.scheduler.enqueue import enqueue
from pedro.app.scheduler.runner import ProactivePlanRunner
from pedro.app.tests.stubs import StubDatabases


class _StubBot:
    async def send_message(self, *, chat_id: int, text: str) -> None:
        return None


def _seed(db: StubDatabases) -> None:
    db.docs[("settings", "default")] = {
        "$id": "default",
        "$collectionId": "settings",
        "key": "default",
        "tone": "bro",
        "proactiveMessages": True,
        "checkinFrequency": "medium",
        "quietHoursStart": "00:00",
        "quietHoursEnd": "00:00",
    }
    db.docs[("owner_profile", "owner_1")] = {
        "$id": "owner_1",
        "$collectionId": "owner_profile",
        "telegramUserId": "u1",
        "telegramChatId": "1",
        "displayName": "Alex",
        "timezone": "UTC",
    }


def _runner(db: StubDatabases) -> ProactivePlanRunner:
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_repo = TransactionsRepository(db, "pedro_prod")
    return ProactivePlanRunner(
        scheduled_repo=ScheduledMessagesRepository(db, "pedro_prod"),
        owner_repo=OwnerProfileRepository(db, "pedro_prod"),
        settings_repo=SettingsRepository(db, "pedro_prod"),
        budgets_service=BudgetsService(
            BudgetsRepository(db, "pedro_prod"), tx_repo, cats, "pedro_prod"
        ),
        goals_service=GoalsService(GoalsRepository(db, "pedro_prod"), "pedro_prod"),
        tx_repo=tx_repo,
        memories_repo=MemoriesRepository(db, "pedro_prod"),
        events_repo=ConversationEventsRepository(db, "pedro_prod"),
    )


def test_runner_enqueues_random_checkin_and_weekly_review() -> None:
    async def run() -> None:
        db = StubDatabases()
        _seed(db)
        runner = _runner(db)
        count = await runner.run_once()
        assert count >= 2
        scheduled = [
            d for (c, _), d in db.docs.items() if c == COLLECTION_SCHEDULED_MESSAGES
        ]
        kinds = {d.get("kind") for d in scheduled}
        assert "random_checkin" in kinds
        assert "weekly_review" in kinds

    asyncio.run(run())


def test_runner_dedups_threshold_warning_per_budget() -> None:
    async def run() -> None:
        db = StubDatabases()
        _seed(db)
        now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        db.docs[(COLLECTION_BUDGETS, "b1")] = {
            "$id": "b1",
            "$collectionId": "budgets",
            "name": "Food",
            "categoryId": "c1",
            "amount": 100_000,
            "period": "monthly",
            "periodStart": "2026-06-01",
            "periodEnd": "2026-06-30",
            "warningThreshold": 0.75,
            "hardLimitThreshold": 1.0,
            "status": "active",
        }
        for i in range(3):
            db.docs[(COLLECTION_TRANSACTIONS, f"t{i}")] = {
                "$id": f"t{i}",
                "$collectionId": "transactions",
                "type": "expense",
                "amount": 30_000,
                "categoryId": "c1",
                "date": "2026-06-01",
            }
        runner = _runner(db)
        first = await runner.run_once(now_utc=now)
        second = await runner.run_once(now_utc=now)
        assert first >= 1
        scheduled = [
            d
            for (c, _), d in db.docs.items()
            if c == COLLECTION_SCHEDULED_MESSAGES and d.get("kind") == "threshold_warning"
        ]
        assert len(scheduled) == 1
        assert second < first

    asyncio.run(run())


def test_runner_dedups_goal_celebration_per_goal() -> None:
    async def run() -> None:
        db = StubDatabases()
        _seed(db)
        now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        db.docs[(COLLECTION_GOALS, "g1")] = {
            "$id": "g1",
            "$collectionId": "goals",
            "name": "Macbook",
            "targetAmount": 2_000_000,
            "currentAmount": 2_000_000,
            "status": "active",
        }
        runner = _runner(db)
        await runner.run_once(now_utc=now)
        await runner.run_once(now_utc=now)
        celebs = [
            d
            for (c, _), d in db.docs.items()
            if c == COLLECTION_SCHEDULED_MESSAGES and d.get("kind") == "goal_celebration"
        ]
        assert len(celebs) == 1

    asyncio.run(run())


def test_runner_dedups_weekly_review_per_iso_week() -> None:
    async def run() -> None:
        db = StubDatabases()
        _seed(db)
        now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        runner = _runner(db)
        await runner.run_once(now_utc=now)
        await runner.run_once(now_utc=now)
        reviews = [
            d
            for (c, _), d in db.docs.items()
            if c == COLLECTION_SCHEDULED_MESSAGES and d.get("kind") == "weekly_review"
        ]
        assert len(reviews) == 1

    asyncio.run(run())


def test_runner_random_checkin_caps_via_last_sent() -> None:
    async def run() -> None:
        db = StubDatabases()
        _seed(db)
        now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        recent = (now - timedelta(hours=1)).isoformat()
        db.docs[(COLLECTION_SCHEDULED_MESSAGES, "s_old")] = {
            "$id": "s_old",
            "$collectionId": "scheduled_messages",
            "kind": "random_checkin",
            "status": "sent",
            "sentAt": recent,
        }
        runner = _runner(db)
        count = await runner.run_once(now_utc=now)
        checkins = [
            d
            for (c, _), d in db.docs.items()
            if c == COLLECTION_SCHEDULED_MESSAGES
            and d.get("kind") == "random_checkin"
            and d.get("$id") != "s_old"
        ]
        assert checkins == []
        assert "random_checkin" not in [
            d.get("kind")
            for d in [
                dd
                for (cc, _), dd in db.docs.items()
                if cc == COLLECTION_SCHEDULED_MESSAGES
            ]
            if d.get("$id") != "s_old"
        ]
        assert count >= 0

    asyncio.run(run())


def test_runner_returns_zero_when_load_fails() -> None:
    async def run() -> None:
        class _Boom:
            async def list_documents(self, *a, **kw):
                raise RuntimeError("boom")

        class _Repo:
            def __init__(self):
                self._db = _Boom()
                self._db_id = "pedro_prod"

        from pedro.app.appwrite.repositories import OwnerProfileRepository

        runner = ProactivePlanRunner(
            scheduled_repo=_Repo(),  # type: ignore[arg-type]
            owner_repo=OwnerProfileRepository(_Boom(), "pedro_prod"),
            settings_repo=SettingsRepository(_Boom(), "pedro_prod"),
            budgets_service=_Repo(),  # type: ignore[arg-type]
            goals_service=_Repo(),  # type: ignore[arg-type]
            tx_repo=_Repo(),  # type: ignore[arg-type]
            memories_repo=_Repo(),  # type: ignore[arg-type]
            events_repo=_Repo(),  # type: ignore[arg-type]
        )
        count = await runner.run_once()
        assert count == 0

    asyncio.run(run())


def test_runner_dedup_key_handles_missing_ids() -> None:
    key = ProactivePlanRunner._dedup_key(
        "threshold_warning",
        {"budget_status": {"budget": {}}},
        now_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
    )
    assert key is None
    key = ProactivePlanRunner._dedup_key(
        "threshold_warning",
        {"budget_status": {"budget": {"name": "Food"}}},
        now_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
    )
    assert key == "threshold_warning:Food:warn:2026-06-01"
    key = ProactivePlanRunner._dedup_key(
        "threshold_warning",
        {"budget_status": {"budget": {"name": "Food"}, "hard_limit": True}},
        now_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
    )
    assert key == "threshold_warning:Food:hard:2026-06-01"
    key = ProactivePlanRunner._dedup_key(
        "weekly_review",
        {},
        now_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
    )
    assert key == "weekly_review:2026-W23"
    # Only one check-in may be pending at a time — constant key.
    key = ProactivePlanRunner._dedup_key("random_checkin", {}, now_utc=None)
    assert key == "random_checkin"


def test_runner_loads_memories_tx_and_events() -> None:
    async def run() -> None:
        db = StubDatabases()
        _seed(db)
        now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        db.docs[(COLLECTION_MEMORIES, "m1")] = {
            "$id": "m1",
            "$collectionId": "memories",
            "kind": "preference",
            "content": "loves pour-over",
            "importance": 4,
        }
        db.docs[(COLLECTION_TRANSACTIONS, "t1")] = {
            "$id": "t1",
            "$collectionId": "transactions",
            "type": "expense",
            "amount": 5_000,
            "date": "2026-05-30",
        }
        db.docs[(COLLECTION_CONVERSATION_EVENTS, "e1")] = {
            "$id": "e1",
            "$collectionId": "conversation_events",
            "userMessage": "spent 5k on coffee",
            "assistantMessage": "lol okay",
        }
        runner = _runner(db)
        await runner.run_once(now_utc=now)
        scheduled = [
            d
            for (c, _), d in db.docs.items()
            if c == COLLECTION_SCHEDULED_MESSAGES and d.get("kind") == "random_checkin"
        ]
        assert scheduled
        import json

        payload = json.loads(scheduled[0]["payload"])
        ctx = payload["context"]
        assert ctx["memories"][0]["content"] == "loves pour-over"
        assert ctx["last_user_messages"] == ["spent 5k on coffee"]
        assert any(t.get("amount") == 5_000 for t in ctx["recent_transactions"])

    asyncio.run(run())


def test_engine_plan_once_calls_runner() -> None:
    async def run() -> None:
        db = StubDatabases()
        _seed(db)
        repo = ScheduledMessagesRepository(db, "pedro_prod")
        bot = _StubBot()
        d = MessageDispatcher(bot=bot, repo=repo, chat_id=42)
        runner = _runner(db)
        engine = SchedulerEngine(
            repo=repo, dispatcher=d, tick_seconds=60, plan_runner=runner
        )
        assert engine.last_plan_run_at is None
        n = await engine.plan_once()
        assert n >= 1
        assert engine.last_plan_run_at is not None
        assert engine.enqueued_count == n

    asyncio.run(run())


def test_engine_plan_due_respects_interval() -> None:
    db = StubDatabases()
    _seed(db)
    repo = ScheduledMessagesRepository(db, "pedro_prod")
    d = MessageDispatcher(bot=_StubBot(), repo=repo, chat_id=42)
    runner = _runner(db)
    engine = SchedulerEngine(
        repo=repo,
        dispatcher=d,
        tick_seconds=60,
        plan_runner=runner,
        plan_interval_seconds=300,
    )
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    assert engine._plan_due(now) is True
    engine.last_plan_run_at = now
    assert engine._plan_due(now + timedelta(seconds=60)) is False
    assert engine._plan_due(now + timedelta(seconds=400)) is True
    engine2 = SchedulerEngine(
        repo=repo, dispatcher=d, tick_seconds=60, plan_runner=None
    )
    assert engine2._plan_due(now) is False
