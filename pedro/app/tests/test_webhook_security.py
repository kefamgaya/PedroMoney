import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.telegram.security import (  # noqa: E402
    is_owner_chat,
    is_valid_webhook_secret,
)


def test_valid_webhook_secret() -> None:
    assert is_valid_webhook_secret("super-secret") is True


def test_invalid_webhook_secret() -> None:
    assert is_valid_webhook_secret("wrong") is False


def test_missing_webhook_secret() -> None:
    assert is_valid_webhook_secret(None) is False
    assert is_valid_webhook_secret("") is False


def test_owner_chat_match() -> None:
    assert is_owner_chat(123456) is True


def test_owner_chat_mismatch() -> None:
    assert is_owner_chat(999999) is False


def test_owner_chat_none() -> None:
    assert is_owner_chat(None) is False
