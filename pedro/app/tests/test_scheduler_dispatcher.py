"""Tests for the proactive message dispatcher."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.llm import StubLLM
from pedro.app.appwrite.repositories import ScheduledMessagesRepository
from pedro.app.scheduler.dispatcher import MessageDispatcher, render_template_text
from pedro.app.scheduler.enqueue import enqueue
from pedro.app.tests.stubs import StubDatabases


class _StubBot:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.fail_n = 0

    async def send_message(self, *, chat_id: int, text: str) -> None:
        if self.fail_n > 0:
            self.fail_n -= 1
            raise RuntimeError("telegram 503")
        self.sent.append((chat_id, text))


def _repo() -> ScheduledMessagesRepository:
    return ScheduledMessagesRepository(StubDatabases(), "pedro_prod")


def _open_settings() -> dict[str, str]:
    return {"quietHoursStart": "00:00", "quietHoursEnd": "00:00"}


def test_render_template_text_threshold() -> None:
    text = render_template_text(
        "threshold_warning",
        {
            "tone": "bro",
            "budget_status": {
                "budget": {"name": "Food", "amount": 100_000},
                "spent": 110_000,
                "hard_limit": True,
            },
        },
    )
    assert "hard limit" in text.lower()


def test_render_template_text_unknown_kind_returns_empty() -> None:
    assert render_template_text("mystery", {}) == ""


def test_dispatch_template_threshold_marks_sent() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(
            bot=bot, repo=repo, chat_id=42, settings_provider=_open_settings
        )
        doc = await enqueue(
            repo,
            kind="threshold_warning",
            payload={
                "tone": "bro",
                "budget_status": {
                    "budget": {"name": "Food", "amount": 100_000},
                    "spent": 110_000,
                    "hard_limit": True,
                },
            },
            run_at=datetime.now(timezone.utc),
        )
        status = await d.dispatch(doc)
        assert status == "sent"
        assert len(bot.sent) == 1
        assert "Food" in bot.sent[0][1]
        updated = await repo.get(doc["$id"])
        assert updated["status"] == "sent"
        assert updated["sentAt"]

    asyncio.run(run())


def test_dispatch_template_weekly_review() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(
            bot=bot, repo=repo, chat_id=42, settings_provider=_open_settings
        )
        doc = await enqueue(
            repo,
            kind="weekly_review",
            payload={
                "tone": "bro",
                "owner_name": "Alex",
                "summary": {
                    "total_income": 100,
                    "total_expenses": 50,
                    "net": 50,
                    "goals": [],
                },
            },
            run_at=datetime.now(timezone.utc),
        )
        status = await d.dispatch(doc)
        assert status == "sent"
        assert "Alex" in bot.sent[0][1]

    asyncio.run(run())


def test_dispatch_checkin_calls_llm_and_sends() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        llm = StubLLM(
            scripted=[
                "Hey Alex, your coffee budget is at 60% — you okay with that? Bestie, you still have 12k to play with."
            ]
        )
        d = MessageDispatcher(
            bot=bot,
            repo=repo,
            chat_id=42,
            llm=llm,  # type: ignore[arg-type]
            settings_provider=_open_settings,
        )
        doc = await enqueue(
            repo,
            kind="random_checkin",
            payload={
                "tone": "bro",
                "context": {
                    "owner": {"displayName": "Alex"},
                    "now": datetime.now(timezone.utc).isoformat(),
                    "memories": [],
                    "active_budgets": [
                        {"budget": {"name": "Coffee", "amount": 30_000}, "spent": 18_000}
                    ],
                    "active_goals": [],
                    "recent_transactions": [],
                    "last_user_messages": [],
                },
            },
            run_at=datetime.now(timezone.utc),
        )
        status = await d.dispatch(doc)
        assert status == "sent"
        assert len(llm.calls) == 1
        assert len(bot.sent) == 1
        assert "Alex" in bot.sent[0][1]
        updated = await repo.get(doc["$id"])
        assert updated["status"] == "sent"

    asyncio.run(run())


def test_dispatch_checkin_fails_when_no_llm() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(
            bot=bot, repo=repo, chat_id=42, llm=None, settings_provider=_open_settings
        )
        doc = await enqueue(
            repo,
            kind="random_checkin",
            payload={
                "tone": "bro",
                "context": {"owner": None, "now": None, "memories": []},
            },
            run_at=datetime.now(timezone.utc),
        )
        status = await d.dispatch(doc)
        assert status == "failed"
        assert bot.sent == []
        updated = await repo.get(doc["$id"])
        assert updated["status"] == "failed"
        assert "llm" in updated["error"]

    asyncio.run(run())


def test_dispatch_checkin_fails_when_llm_returns_empty() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        llm = StubLLM(scripted=[""])
        d = MessageDispatcher(
            bot=bot,
            repo=repo,
            chat_id=42,
            llm=llm,  # type: ignore[arg-type]
            settings_provider=_open_settings,
        )
        doc = await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bro", "context": {"owner": None, "now": None, "memories": []}},
            run_at=datetime.now(timezone.utc),
        )
        status = await d.dispatch(doc)
        assert status == "failed"

    asyncio.run(run())


def test_dispatch_checkin_requeues_on_llm_exception() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()

        class _Boom:
            async def chat(self, messages, **kwargs):
                raise RuntimeError("llm down")

        d = MessageDispatcher(
            bot=bot,
            repo=repo,
            chat_id=42,
            llm=_Boom(),  # type: ignore[arg-type]
            settings_provider=_open_settings,
        )
        doc = await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bro", "context": {"owner": None, "now": None, "memories": []}},
            run_at=datetime.now(timezone.utc),
        )
        status = await d.dispatch(doc)
        assert status == "pending"
        updated = await repo.get(doc["$id"])
        assert updated["status"] == "pending"
        assert updated["attempts"] == 1

    asyncio.run(run())


def test_dispatch_checkin_reschedules_in_quiet_hours() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        llm = StubLLM(scripted=["morning bro"])
        d = MessageDispatcher(
            bot=bot,
            repo=repo,
            chat_id=42,
            llm=llm,  # type: ignore[arg-type]
            settings_provider=lambda: {"quietHoursStart": "00:00", "quietHoursEnd": "23:59"},
        )
        doc = await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bro", "context": {"owner": None, "now": None, "memories": []}},
            run_at=datetime.now(timezone.utc),
        )
        original_run_at = doc["scheduledFor"]
        status = await d.dispatch(doc)
        assert status == "pending"
        assert bot.sent == []
        updated = await repo.get(doc["$id"])
        assert updated["scheduledFor"] >= original_run_at

    asyncio.run(run())


def test_dispatch_marks_failed_for_unknown_kind() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        d = MessageDispatcher(
            bot=bot, repo=repo, chat_id=42, settings_provider=_open_settings
        )
        doc = await enqueue(
            repo,
            kind="mystery_kind",
            payload={},
            run_at=datetime.now(timezone.utc),
        )
        status = await d.dispatch(doc)
        assert status == "failed"

    asyncio.run(run())


def test_dispatch_uses_custom_send_fn() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        captured: list[tuple[int, str]] = []

        async def my_send(chat_id: int, text: str) -> None:
            captured.append((chat_id, text))

        d = MessageDispatcher(
            bot=bot, repo=repo, chat_id=99, send=my_send, settings_provider=_open_settings
        )
        doc = await enqueue(
            repo,
            kind="goal_celebration",
            payload={
                "tone": "bro",
                "goal": {"name": "Macbook", "targetAmount": 100, "currentAmount": 100},
            },
            run_at=datetime.now(timezone.utc),
        )
        await d.dispatch(doc)
        assert len(captured) == 1
        assert captured[0][0] == 99
        assert bot.sent == []

    asyncio.run(run())


def test_dispatch_retries_then_succeeds() -> None:
    async def run() -> None:
        repo = _repo()
        bot = _StubBot()
        bot.fail_n = 1
        d = MessageDispatcher(
            bot=bot, repo=repo, chat_id=42, settings_provider=_open_settings
        )
        doc = await enqueue(
            repo,
            kind="threshold_warning",
            payload={
                "tone": "bro",
                "budget_status": {
                    "budget": {"name": "Food", "amount": 100_000},
                    "spent": 110_000,
                    "hard_limit": True,
                },
            },
            run_at=datetime.now(timezone.utc),
        )
        s1 = await d.dispatch(doc)
        if s1 == "pending":
            updated = await repo.get(doc["$id"])
            updated["scheduledFor"] = datetime.now(timezone.utc).isoformat()
            s2 = await d.dispatch(updated)
            assert s2 == "sent"
        else:
            assert s1 == "sent"

    asyncio.run(run())
