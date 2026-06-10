import hmac

from pedro.app.config import get_settings


def is_valid_webhook_secret(provided: str | None) -> bool:
    expected = get_settings().telegram_webhook_secret
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode(), expected.encode())


def is_owner_chat(chat_id: int | None) -> bool:
    if chat_id is None:
        return False
    return chat_id == get_settings().pedro_owner_chat_id
