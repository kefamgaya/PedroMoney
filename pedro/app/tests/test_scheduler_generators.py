"""Tests for proactive message generators (event-driven + LLM check-in)."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.llm import StubLLM
from pedro.app.scheduler.generators import (
    goal_celebration,
    llm_checkin,
    threshold_warning,
    weekly_review,
)


def test_threshold_warning_hard_limit() -> None:
    text = threshold_warning(
        budget_status={
            "budget": {"name": "Food", "amount": 100_000},
            "spent": 110_000,
            "hard_limit": True,
        },
        tone="bestie",
    )
    assert "hard limit" in text.lower()
    assert "110,000" in text


def test_threshold_warning_warning_state() -> None:
    text = threshold_warning(
        budget_status={
            "budget": {"name": "Food", "amount": 100_000},
            "spent": 80_000,
            "warning": True,
        },
        tone="gentle",
    )
    assert "close to" in text.lower() or "warning" in text.lower()


def test_threshold_warning_no_flag_neutral() -> None:
    text = threshold_warning(
        budget_status={
            "budget": {"name": "Food", "amount": 100_000},
            "spent": 10_000,
        },
        tone="bestie",
    )
    assert "Budget update" in text


def test_goal_celebration_uses_target_and_current() -> None:
    text = goal_celebration(
        goal={"name": "Macbook", "targetAmount": 2_000_000, "currentAmount": 2_000_000},
        tone="bestie",
    )
    assert "Macbook" in text
    assert "2,000,000" in text


def test_weekly_review_renders_summary() -> None:
    text = weekly_review(
        summary={
            "total_income": 500_000,
            "total_expenses": 320_000,
            "net": 180_000,
            "goals": [
                {"name": "Macbook", "targetAmount": 2_000_000, "currentAmount": 1_200_000}
            ],
        },
        tone="bestie",
        owner_name="Alex",
    )
    assert "Alex" in text
    assert "500,000" in text
    assert "320,000" in text
    assert "180,000" in text
    assert "Macbook" in text


def test_weekly_review_empty_goals_skips_bullets() -> None:
    text = weekly_review(
        summary={"total_income": 0, "total_expenses": 0, "net": 0, "goals": []},
        tone="gentle",
        owner_name=None,
    )
    assert "Goals" not in text


def test_llm_checkin_returns_llm_reply() -> None:
    async def run() -> None:
        llm = StubLLM(scripted=["Morning, bestie. Coffee budget at 60% — you okay with that?"])
        text = await llm_checkin(
            llm,
            context={
                "owner": {"displayName": "Alex"},
                "now": datetime(2026, 6, 1, 8, 0).isoformat(),
                "memories": [{"kind": "preference", "content": "loves pour-over"}],
                "active_budgets": [
                    {"budget": {"name": "Coffee", "amount": 30_000}, "spent": 18_000}
                ],
                "active_goals": [],
                "recent_transactions": [],
                "last_user_messages": [],
            },
            tone="bestie",
        )
        assert "Coffee" in text
        assert "Alex" in text or "bestie" in text.lower()

    asyncio.run(run())


def test_llm_checkin_passes_context_to_llm() -> None:
    async def run() -> None:
        llm = StubLLM(scripted=["Hello there."])
        await llm_checkin(
            llm,
            context={
                "owner": {"displayName": "Alex"},
                "now": datetime(2026, 6, 1, 8, 0).isoformat(),
                "memories": [
                    {"kind": "preference", "content": "loves pour-over"},
                    {"kind": "habit", "content": "runs 3x a week"},
                ],
                "active_budgets": [
                    {"budget": {"name": "Food", "amount": 100_000}, "spent": 60_000}
                ],
                "active_goals": [
                    {"name": "Macbook", "targetAmount": 2_000_000, "currentAmount": 500_000}
                ],
                "recent_transactions": [
                    {"amount": 5000, "category": "coffee", "merchant": "Local Cafe"}
                ],
                "last_user_messages": ["spent 5k on coffee"],
            },
            tone="bestie",
        )
        assert len(llm.calls) == 1
        sys_prompt = llm.calls[0]["messages"][0]["content"]
        user_prompt = llm.calls[0]["messages"][1]["content"]
        assert "bestie" in sys_prompt.lower()
        assert "Alex" in user_prompt
        assert "loves pour-over" in user_prompt
        assert "Macbook" in user_prompt
        assert "Local Cafe" in user_prompt

    asyncio.run(run())


def test_llm_checkin_returns_empty_when_llm_empty() -> None:
    async def run() -> None:
        llm = StubLLM(scripted=[""])
        text = await llm_checkin(
            llm, context={"owner": None, "now": None}, tone="bestie"
        )
        assert text == ""

    asyncio.run(run())


def test_llm_checkin_propagates_llm_exception() -> None:
    async def run() -> None:
        class _Boom:
            async def chat(self, messages, **kwargs):
                raise RuntimeError("upstream 502")

        try:
            await llm_checkin(  # type: ignore[arg-type]
                _Boom(), context={"owner": None, "now": None}, tone="bestie"
            )
            assert False, "expected exception"
        except RuntimeError as exc:
            assert "upstream 502" in str(exc)

    asyncio.run(run())


def test_llm_checkin_truncates_memory_list() -> None:
    async def run() -> None:
        llm = StubLLM(scripted=["ok"])
        await llm_checkin(
            llm,
            context={
                "owner": None,
                "now": None,
                "memories": [{"content": f"m{i}"} for i in range(50)],
            },
            tone="bestie",
        )
        user_prompt = llm.calls[0]["messages"][1]["content"]
        assert "m0" in user_prompt
        assert "m4" in user_prompt
        assert "m10" not in user_prompt
        assert "m49" not in user_prompt

    asyncio.run(run())
