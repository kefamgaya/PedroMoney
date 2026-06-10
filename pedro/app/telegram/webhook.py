import asyncio

from fastapi import APIRouter, Header, HTTPException, Request, status
from aiogram import Bot, Dispatcher
from aiogram.types import Update

from pedro.app.appwrite.client import get_databases
from pedro.app.config import get_settings
from pedro.app.logging_config import get_logger
from pedro.app.telegram.idempotency import claim_update, seen_update
from pedro.app.telegram.security import is_owner_chat, is_valid_webhook_secret
from pedro.app.telegram.update_context import (
    reset_current_update_id,
    set_current_update_id,
)

router = APIRouter()
log = get_logger(__name__)

# Keep strong references so in-flight update tasks aren't garbage collected.
_background_tasks: set[asyncio.Task] = set()


@router.post("/api/webhook")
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
            # Claim before processing: a Telegram retry arriving while this
            # delivery is still mid-flight (slow LLM call) must not be
            # processed twice. The claim row's deterministic id makes the
            # second create fail atomically.
            if not await claim_update(
                databases,
                database_id=settings.appwrite_database_id,
                update_id=update_id,
            ):
                log.info("webhook_duplicate_claim", update_id=update_id)
                return {"ok": True}
        except Exception as exc:
            log.warning("idempotency_check_skipped", error=str(exc))

    bot: Bot = request.app.state.bot
    dispatcher: Dispatcher = request.app.state.dispatcher
    log.info(
        "webhook_received",
        update_id=update_id,
        chat_id=chat_id,
        message_type=_classify_update(update),
        text_preview=_text_preview(update),
    )
    # Ack Telegram immediately and process in the background. Holding the
    # response open for the whole LLM pipeline makes Telegram time out and
    # retry — the duplicate-transaction path, not an edge case.
    task = asyncio.create_task(_process_update(bot, dispatcher, update, update_id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return {"ok": True}


async def _process_update(
    bot: Bot, dispatcher: Dispatcher, update: Update, update_id: str | None
) -> None:
    token = set_current_update_id(update_id)
    try:
        await dispatcher.feed_update(bot, update)
    except Exception as exc:
        log.error("update_processing_failed", update_id=update_id, error=str(exc))
    finally:
        reset_current_update_id(token)


def _extract_chat_id(update: Update) -> int | None:
    if update.message and update.message.chat:
        return update.message.chat.id
    if update.edited_message and update.edited_message.chat:
        return update.edited_message.chat.id
    if update.callback_query and update.callback_query.message:
        return update.callback_query.message.chat.id
    return None


def _classify_update(update: Update) -> str:
    if update.message is not None:
        return "message"
    if update.edited_message is not None:
        return "edited_message"
    if update.callback_query is not None:
        return "callback_query"
    if update.inline_query is not None:
        return "inline_query"
    return "other"


def _text_preview(update: Update, *, limit: int = 80) -> str | None:
    """First ``limit`` chars of the inbound text/command, or None."""
    text: str | None = None
    if update.message is not None and update.message.text is not None:
        text = update.message.text
    elif update.edited_message is not None and update.edited_message.text is not None:
        text = update.edited_message.text
    elif update.callback_query is not None and update.callback_query.data is not None:
        text = update.callback_query.data
    if text is None:
        return None
    return text if len(text) <= limit else text[:limit] + "..."
