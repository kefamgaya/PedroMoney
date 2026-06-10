import asyncio

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from pedro.app.agent.container import get_orchestrator
from pedro.app.logging_config import get_logger
from pedro.app.telegram.security import is_owner_chat
from pedro.app.telegram.update_context import get_current_update_id

router = Router(name="main")
log = get_logger(__name__)

# The orchestrator keeps per-conversation state (pending confirmations),
# so messages must be handled one at a time even though the webhook acks
# and dispatches them concurrently.
_handle_lock = asyncio.Lock()


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    if not is_owner_chat(message.chat.id):
        log.warning("non_owner_start", chat_id=message.chat.id)
        return
    reply = (
        "Yo, Pedro here. I'll log your money, watch your budgets, and roast you "
        "exactly enough to keep your savings alive. Send me what you spent."
    )
    await message.answer(reply)
    log.info("message_replied", chat_id=message.chat.id, text_preview=reply)


@router.message(F.text)
async def handle_text(message: Message) -> None:
    if not is_owner_chat(message.chat.id):
        log.warning("non_owner_message", chat_id=message.chat.id)
        return
    preview = (message.text or "")[:80]
    log.info("message_received", chat_id=message.chat.id, text_preview=preview)
    try:
        orchestrator = get_orchestrator()
        async with _handle_lock:
            response = await orchestrator.handle(
                message.text or "", update_id=get_current_update_id()
            )
    except Exception as exc:
        log.error("orchestrator_failed", error=str(exc))
        await message.answer("Something broke on my end. Try again in a sec.")
        return
    if response.text:
        await message.answer(response.text)
        log.info(
            "message_replied",
            chat_id=message.chat.id,
            text_preview=response.text[:80],
            source=response.source,
        )
