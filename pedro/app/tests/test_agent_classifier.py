import asyncio
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import pytest

from pedro.app.agent.intent_classifier import IntentClassifier, _extract_amount
from pedro.app.agent.intents import Intent


def test_amount_parser_k() -> None:
    assert _extract_amount("45k") == 45000
    assert _extract_amount("spent 25K today") == 25000


def test_amount_parser_m() -> None:
    assert _extract_amount("1.2m") == 1200000
    assert _extract_amount("got 3M salary") == 3_000_000


def test_amount_parser_bare() -> None:
    assert _extract_amount("paid 50000") == 50000
    assert _extract_amount("nothing here") is None


@pytest.mark.asyncio
async def test_command_routing() -> None:
    c = IntentClassifier()
    assert await c.classify("/expense 25k lunch") == Intent.ADD_TRANSACTION
    assert await c.classify("/budget") == Intent.ASK_BUDGET
    assert await c.classify("/goals") == Intent.GOAL_STATUS
    assert await c.classify("/settings") == Intent.UPDATE_SETTINGS
    assert await c.classify("/review") == Intent.WEEKLY_REVIEW


@pytest.mark.asyncio
async def test_expense_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("I spent 45k on pizza") == Intent.ADD_TRANSACTION
    assert await c.classify("paid 20000 for transport") == Intent.ADD_TRANSACTION
    assert await c.classify("I bought lunch") == Intent.ADD_TRANSACTION


@pytest.mark.asyncio
async def test_income_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("got paid 1.2m salary") == Intent.ADD_TRANSACTION
    assert await c.classify("I received salary") == Intent.ADD_TRANSACTION


@pytest.mark.asyncio
async def test_budget_question() -> None:
    c = IntentClassifier()
    assert await c.classify("how is my food budget?") == Intent.ASK_BUDGET
    assert await c.classify("can I afford 50k?") == Intent.ASK_BUDGET


@pytest.mark.asyncio
async def test_goal_status_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("how is my macbook goal?") == Intent.GOAL_STATUS
    assert await c.classify("are we saving?") == Intent.GOAL_STATUS


@pytest.mark.asyncio
async def test_goal_creation_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("I want to save 3m for a MacBook") == Intent.CREATE_GOAL


@pytest.mark.asyncio
async def test_delete_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("delete my last transaction") == Intent.DELETE_TRANSACTION
    assert await c.classify("remove goal Macbook") == Intent.DELETE_GOAL


@pytest.mark.asyncio
async def test_period_summary_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("what did I spend today?") == Intent.PERIOD_SUMMARY
    assert await c.classify("monthly transaction summary") == Intent.PERIOD_SUMMARY


@pytest.mark.asyncio
async def test_settings_change_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("lower the roast to 2") == Intent.UPDATE_SETTINGS
    assert await c.classify("roast off please") == Intent.UPDATE_SETTINGS


@pytest.mark.asyncio
async def test_weekly_review_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("weekly summary please") == Intent.WEEKLY_REVIEW


@pytest.mark.asyncio
async def test_correction_detection() -> None:
    c = IntentClassifier()
    assert await c.classify("actually it was 30k not 25k") == Intent.CORRECTION


@pytest.mark.asyncio
async def test_bro_chat_fallback() -> None:
    c = IntentClassifier()
    assert await c.classify("hello there") == Intent.BESTIE_CHAT
    assert await c.classify("how are you?") == Intent.BESTIE_CHAT


@pytest.mark.asyncio
async def test_unknown_text_returns_bro_chat() -> None:
    c = IntentClassifier()
    assert await c.classify("") == Intent.UNKNOWN
    assert await c.classify("just rambling") == Intent.BESTIE_CHAT


@pytest.mark.asyncio
async def test_llm_fallback_used_when_no_rule_match() -> None:
    async def fake_llm(text: str, allowed: list[str]) -> str:
        return "weekly_review"

    c = IntentClassifier(llm_classify=fake_llm)
    assert await c.classify("anything goes here") == Intent.WEEKLY_REVIEW


@pytest.mark.asyncio
async def test_llm_fallback_failure_returns_bro_chat() -> None:
    async def fake_llm(text: str, allowed: list[str]) -> str:
        raise ValueError("nope")

    c = IntentClassifier(llm_classify=fake_llm)
    assert await c.classify("anything goes here") == Intent.BESTIE_CHAT
