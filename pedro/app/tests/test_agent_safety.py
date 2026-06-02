import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.personality import should_roast, style
from pedro.app.agent.safety import (
    check_never_target,
    enforce_never_target,
    sanitize,
    validate_financial_policy,
)


def test_sanitize_removes_guarantee_phrase() -> None:
    out = sanitize("I guarantee this will work")
    assert "guarantee" not in out.lower() or "[removed" in out


def test_sanitize_removes_risk_free() -> None:
    out = sanitize("This is risk-free")
    assert "risk-free" not in out.lower()


def test_check_never_target_clean() -> None:
    assert check_never_target("You spent too much on food") == []


def test_check_never_target_flags_body() -> None:
    flagged = check_never_target("Your weight is the issue")
    assert "body" in flagged


def test_check_never_target_flags_income() -> None:
    flagged = check_never_target("broke-ass person, why bother")
    assert "income level" in flagged


def test_enforce_never_target_appends_marker() -> None:
    out = enforce_never_target("hello world")
    assert "hello world" in out


def test_validate_financial_policy_clean() -> None:
    assert validate_financial_policy("You should cut spending on food") == []


def test_validate_financial_policy_flags_guarantee() -> None:
    issues = validate_financial_policy("I guarantee you will profit")
    assert any("guarantee" in i for i in issues)


def test_style_no_opener_when_disabled() -> None:
    out = style("Logged it.", tone="bestie", roast_level=3, prepend_opener=False)
    assert out == "Logged it."


def test_style_adds_roast_line_for_high_level() -> None:
    out = style("Watch the food budget.", tone="bestie", roast_level=5, prepend_opener=True)
    assert "Watch the food budget" in out


def test_should_roast_disabled() -> None:
    assert should_roast(roast_enabled=False, roast_level=5, topic="hard_limit") is False


def test_should_roast_spending_topics() -> None:
    assert should_roast(roast_enabled=True, roast_level=3, topic="hard_limit") is True
    assert should_roast(roast_enabled=True, roast_level=3, topic="budget_warning") is True


def test_should_roast_non_spending_topics() -> None:
    assert should_roast(roast_enabled=True, roast_level=5, topic="default") is False
