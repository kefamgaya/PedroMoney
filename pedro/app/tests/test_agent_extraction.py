import os
from datetime import date

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.extraction import (
    extract_goal,
    extract_settings,
    extract_transaction,
)


def test_extract_expense_with_k() -> None:
    r = extract_transaction("I spent 45k on pizza", today=date(2026, 6, 1))
    assert r.type == "expense"
    assert r.amount == 45000
    assert r.category == "food"
    assert r.date.date() == date(2026, 6, 1)
    assert r.confidence >= 0.8


def test_extract_income() -> None:
    r = extract_transaction("got paid 1.2m salary", today=date(2026, 6, 1))
    assert r.type == "income"
    assert r.amount == 1_200_000
    assert r.category == "salary"


def test_extract_transport() -> None:
    r = extract_transaction("paid 5000 for uber to work", today=date(2026, 6, 1))
    assert r.category == "transport"
    assert r.amount == 5000


def test_extract_yesterday() -> None:
    r = extract_transaction("spent 30k on lunch yesterday", today=date(2026, 6, 5))
    assert r.date.date() == date(2026, 6, 4)


def test_extract_unknown_category_falls_back() -> None:
    r = extract_transaction("paid 10k for something obscure", today=date(2026, 6, 1))
    assert r.category == "other_expense"
    assert r.confidence < 0.8


def test_extract_merchant_with_at() -> None:
    r = extract_transaction("spent 25k on lunch at Java House", today=date(2026, 6, 1))
    assert r.merchant is not None


def test_extract_goal_with_deadline_word() -> None:
    g = extract_goal("I want to save 3m for MacBook by 2026-12-01", today=date(2026, 6, 1))
    assert g["name"].lower().startswith("macbook") or "macbook" in g["name"].lower()
    assert g["target_amount"] == 3_000_000
    assert g["deadline"] == "2026-12-01"


def test_extract_goal_by_december() -> None:
    g = extract_goal("save 5m for a car by December", today=date(2026, 6, 1))
    assert g["target_amount"] == 5_000_000
    assert g["deadline"] is not None
    assert g["deadline"].endswith("-12-31")


def test_extract_settings_lower_roast() -> None:
    s = extract_settings("lower the roast to 2 please")
    assert s["roast_level"] == 2


def test_extract_settings_disable_roast() -> None:
    s = extract_settings("stop roasting me")
    assert s["roast_enabled"] is False


def test_extract_settings_pause_checkins() -> None:
    s = extract_settings("pause check-ins")
    assert s["proactive_messages"] is False


def test_extract_settings_tone_gentle() -> None:
    s = extract_settings("switch tone to gentle")
    assert s["tone"] == "gentle"
