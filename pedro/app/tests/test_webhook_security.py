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
from pedro.app.telegram.webhook import _classify_update, _text_preview  # noqa: E402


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


def test_classify_update_message() -> None:
    from aiogram.types import Chat, Message, Update

    chat = Chat(id=123456, type="private")
    upd = Update(update_id=1, message=Message(message_id=1, date=0, text="hi", chat=chat))
    assert _classify_update(upd) == "message"


def test_classify_update_callback() -> None:
    from aiogram.types import CallbackQuery, Update, User

    upd = Update(
        update_id=2,
        callback_query=CallbackQuery(
            id="x",
            from_user=User(id=123456, is_bot=False, first_name="u"),
            chat_instance="y",
            data="d",
        ),
    )
    assert _classify_update(upd) == "callback_query"


def test_classify_update_other() -> None:
    from aiogram.types import Update

    upd = Update(update_id=3)
    assert _classify_update(upd) == "other"


def test_text_preview_truncates() -> None:
    from aiogram.types import Chat, Message, Update

    long = "x" * 200
    chat = Chat(id=123456, type="private")
    upd = Update(update_id=4, message=Message(message_id=1, date=0, text=long, chat=chat))
    out = _text_preview(upd, limit=10)
    assert out is not None and out.endswith("...") and len(out) == 13


def test_text_preview_short_unchanged() -> None:
    from aiogram.types import Chat, Message, Update

    chat = Chat(id=123456, type="private")
    upd = Update(update_id=5, message=Message(message_id=1, date=0, text="yo", chat=chat))
    assert _text_preview(upd) == "yo"


def test_text_preview_none() -> None:
    from aiogram.types import Update

    upd = Update(update_id=6)
    assert _text_preview(upd) is None
