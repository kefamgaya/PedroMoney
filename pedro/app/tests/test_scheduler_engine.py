"""Tests for the scheduler engine + plan."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import asyncio
from zoneinfo import ZoneInfo

from pedro.app.appwrite.repositories import ScheduledMessagesRepository
from pedro.app.scheduler.dispatcher import MessageDispatcher
from pedro.app.scheduler.engine import SchedulerEngine
from pedro.app.scheduler.enqueue import enqueue
from pedro.app.scheduler.plan import build_proactive_plan
from pedro.app.tests.stubs import StubDatabases


class _StubBot:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, *, chat_id: int, text: str) -> None:
        self.sent.append((chat_id, text))


def _repo() -> ScheduledMessagesRepository:
    return ScheduledMessagesRepository(StubDatabases(), "pedro_prod")


def _open_settings() -> dict[str, str]:
    return {"quietHoursStart": "00:00", "quietHoursEnd": "00:00"}


def test_engine_tick_once_dispatches_due_messages() -> None:
    async def run() -> None:
        from pedro.app.agent.llm import StubLLM

        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(
            bot=bot,
            repo=repo,
            chat_id=42,
            llm=StubLLM(scripted=["hello"]),  # type: ignore[arg-type]
            settings_provider=_open_settings,
        )
        engine = SchedulerEngine(repo=repo, dispatcher=d, tick_seconds=5)
        past = datetime.now(timezone.utc) - timedelta(days=2)
        future = datetime.now(timezone.utc) + timedelta(days=1)
        await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bestie", "context": {"owner": None, "memories": []}},
            run_at=past,
        )
        await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bestie", "context": {"owner": None, "memories": []}},
            run_at=future,
        )
        handled = await engine.tick_once()
        assert handled == 1
        assert len(bot.sent) == 1
        assert engine.dispatched_count == 1
        assert engine.failed_count == 0
        assert engine.last_run_at is not None

    asyncio.run(run())


def test_engine_tick_once_handles_empty_queue() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(bot=bot, repo=repo, chat_id=42)
        engine = SchedulerEngine(repo=repo, dispatcher=d, tick_seconds=5)
        handled = await engine.tick_once()
        assert handled == 0
        assert bot.sent == []
        assert engine.dispatched_count == 0

    asyncio.run(run())


def test_engine_tick_once_swallows_list_due_failure() -> None:
    async def run() -> None:
        class _BoomRepo:
            async def list_due(self, _now_iso):
                raise RuntimeError("appwrite timeout")

        class _DummyDispatcher:
            async def dispatch(self, _doc):
                return "sent"

        engine = SchedulerEngine(
            repo=_BoomRepo(),  # type: ignore[arg-type]
            dispatcher=_DummyDispatcher(),  # type: ignore[arg-type]
            tick_seconds=5,
        )
        handled = await engine.tick_once()
        assert handled == 0

    asyncio.run(run())


def test_engine_start_stop_runs_a_tick() -> None:
    async def run() -> None:
        from pedro.app.agent.llm import StubLLM

        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(
            bot=bot,
            repo=repo,
            chat_id=42,
            llm=StubLLM(scripted=["hi"]),  # type: ignore[arg-type]
            settings_provider=_open_settings,
        )
        engine = SchedulerEngine(repo=repo, dispatcher=d, tick_seconds=1)
        past = datetime.now(timezone.utc) - timedelta(seconds=1)
        await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bestie", "context": {"owner": None, "memories": []}},
            run_at=past,
        )
        engine.start()
        await asyncio.sleep(1.5)
        await engine.stop()
        assert len(bot.sent) >= 1

    asyncio.run(run())


def test_engine_start_is_idempotent() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(bot=bot, repo=repo, chat_id=42)
        engine = SchedulerEngine(repo=repo, dispatcher=d, tick_seconds=60)
        engine.start()
        first = engine._task  # type: ignore[attr-defined]
        engine.start()
        assert engine._task is first  # type: ignore[attr-defined]
        await engine.stop()
        assert engine._task is None  # type: ignore[attr-defined]

    asyncio.run(run())


def test_engine_stop_without_start_is_safe() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(bot=bot, repo=repo, chat_id=42)
        engine = SchedulerEngine(repo=repo, dispatcher=d, tick_seconds=5)
        await engine.stop()
        assert engine._task is None  # type: ignore[attr-defined]

    asyncio.run(run())


def test_engine_increments_failed_count_on_dispatch_error() -> None:
    async def run() -> None:
        class _BoomDispatcher:
            async def dispatch(self, _doc):
                raise RuntimeError("kaboom")

        repo = _repo()
        past = datetime.now(timezone.utc) - timedelta(days=1)
        await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bestie", "context": {}},
            run_at=past,
        )
        engine = SchedulerEngine(
            repo=repo, dispatcher=_BoomDispatcher(), tick_seconds=5  # type: ignore[arg-type]
        )
        await engine.tick_once()
        assert engine.failed_count == 1
        assert engine.dispatched_count == 0

    asyncio.run(run())


def test_plan_includes_random_checkin_and_weekly_review() -> None:
    TZ = ZoneInfo("Africa/Dar_es_Salaam")
    now = datetime(2026, 6, 1, 6, 0, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner={"displayName": "Alex"},
        settings={"tone": "bestie", "checkinFrequency": "medium"},
        active_budgets=[],
        active_goals=[],
        recent_transactions=[],
        memories=[],
    )
    kinds = [k for (k, _, _) in plan]
    assert "random_checkin" in kinds
    assert "weekly_review" in kinds


def test_plan_random_checkin_payload_includes_context() -> None:
    TZ = ZoneInfo("UTC")
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner={"displayName": "Alex"},
        settings={},
        active_budgets=[{"budget": {"name": "Food", "amount": 100_000}, "spent": 60_000}],
        active_goals=[],
        recent_transactions=[{"amount": 5000, "merchant": "Cafe"}],
        memories=[{"kind": "preference", "content": "loves pour-over"}],
        last_user_messages=["spent 5k on coffee"],
    )
    checkin = [p for p in plan if p[0] == "random_checkin"]
    assert len(checkin) == 1
    _, payload, _ = checkin[0]
    ctx = payload["context"]
    assert ctx["owner"]["displayName"] == "Alex"
    assert ctx["memories"][0]["content"] == "loves pour-over"
    assert ctx["active_budgets"][0]["budget"]["name"] == "Food"
    assert ctx["recent_transactions"][0]["merchant"] == "Cafe"
    assert "spent 5k on coffee" in ctx["last_user_messages"]


def test_plan_skips_threshold_warning_when_no_warnings() -> None:
    TZ = ZoneInfo("UTC")
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner=None,
        settings={},
        active_budgets=[
            {"budget": {"name": "Food", "amount": 100_000}, "spent": 5_000}
        ],
        active_goals=[],
        recent_transactions=[],
        memories=[],
    )
    kinds = [k for (k, _, _) in plan]
    assert "threshold_warning" not in kinds


def test_plan_includes_threshold_warning_when_budget_warns() -> None:
    TZ = ZoneInfo("UTC")
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner=None,
        settings={},
        active_budgets=[
            {
                "budget": {"name": "Food", "amount": 100_000},
                "spent": 85_000,
                "warning": True,
            }
        ],
        active_goals=[],
        recent_transactions=[],
        memories=[],
    )
    threshold = [p for p in plan if p[0] == "threshold_warning"]
    assert len(threshold) == 1


def test_plan_includes_goal_celebration_for_hit_goals() -> None:
    TZ = ZoneInfo("UTC")
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner=None,
        settings={},
        active_budgets=[],
        active_goals=[
            {
                "name": "Macbook",
                "status": "active",
                "targetAmount": 2_000_000,
                "currentAmount": 2_000_000,
            }
        ],
        recent_transactions=[],
        memories=[],
    )
    celebs = [p for p in plan if p[0] == "goal_celebration"]
    assert len(celebs) == 1


def test_plan_respects_proactive_disabled() -> None:
    TZ = ZoneInfo("UTC")
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner=None,
        settings={"proactiveMessages": False},
        active_budgets=[],
        active_goals=[],
        recent_transactions=[],
        memories=[],
    )
    assert plan == []


def test_plan_respects_quiet_hours() -> None:
    TZ = ZoneInfo("UTC")
    now = datetime(2026, 6, 1, 23, 30, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner=None,
        settings={},
        active_budgets=[],
        active_goals=[],
        recent_transactions=[],
        memories=[],
    )
    assert plan == []


def test_plan_respects_last_random_cap() -> None:
    TZ = ZoneInfo("UTC")
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    recent_last = datetime(2026, 6, 1, 11, 0, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner=None,
        settings={"checkinFrequency": "low"},
        active_budgets=[],
        active_goals=[],
        recent_transactions=[],
        memories=[],
        last_random_at=recent_last,
    )
    checkins = [p for p in plan if p[0] == "random_checkin"]
    assert checkins == []


def test_plan_run_at_is_in_future() -> None:
    TZ = ZoneInfo("UTC")
    now = datetime(2026, 6, 1, 6, 0, tzinfo=timezone.utc)
    plan = build_proactive_plan(
        now_utc=now,
        owner_tz=TZ,
        owner=None,
        settings={},
        active_budgets=[],
        active_goals=[],
        recent_transactions=[],
        memories=[],
    )
    for kind, _, run_at in plan:
        if kind in {"threshold_warning", "goal_celebration"}:
            continue
        assert run_at > now, f"{kind} run_at {run_at} is not after now {now}"
