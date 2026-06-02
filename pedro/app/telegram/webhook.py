from fastapi import APIRouter, Header, HTTPException, Request, status
from aiogram import Bot, Dispatcher
from aiogram.types import Update

from pedro.app.appwrite.client import get_databases
from pedro.app.config import get_settings
from pedro.app.logging_config import get_logger
from pedro.app.telegram.idempotency import seen_update
from pedro.app.telegram.security import is_owner_chat, is_valid_webhook_secret

router = APIRouter()
log = get_logger(__name__)


@router.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict:
    if not is_valid_webhook_secret(x_telegram_bot_api_secret_token):
        log.warning("webhook_invalid_secret")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

    body = await request.json()
    update = Update.model_validate(body)

    chat_id = _extract_chat_id(update)
    if not is_owner_chat(chat_id):
        log.warning("webhook_non_owner_chat", chat_id=chat_id)
        return {"ok": True}

    update_id = str(update.update_id) if update.update_id is not None else None
    if update_id is not None:
        try:
            settings = get_settings()
            databases = get_databases()
            if await seen_update(
                databases,
                database_id=settings.appwrite_database_id,
                update_id=update_id,
            ):
                log.info("webhook_duplicate", update_id=update_id)
                return {"ok": True}
        except Exception as exc:
            log.warning("idempotency_check_skipped", error=str(exc))

    bot: Bot = request.app.state.bot
    dispatcher: Dispatcher = request.app.state.dispatcher
    await dispatcher.feed_update(bot, update)
    return {"ok": True}


def _extract_chat_id(update: Update) -> int | None:
    if update.message and update.message.chat:
        return update.message.chat.id
    if update.edited_message and update.edited_message.chat:
        return update.edited_message.chat.id
    if update.callback_query and update.callback_query.message:
        return update.callback_query.message.chat.id
    return None
