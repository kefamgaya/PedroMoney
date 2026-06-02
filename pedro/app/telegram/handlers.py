from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from pedro.app.agent.container import get_orchestrator
from pedro.app.logging_config import get_logger
from pedro.app.telegram.security import is_owner_chat

router = Router(name="main")
log = get_logger(__name__)


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    if not is_owner_chat(message.chat.id):
        log.warning("non_owner_start", chat_id=message.chat.id)
        return
    await message.answer(
        "Yo, Pedro here. I'll log your money, watch your budgets, and roast you "
        "exactly enough to keep your savings alive. Send me what you spent."
    )


@router.message(F.text)
async def handle_text(message: Message) -> None:
    if not is_owner_chat(message.chat.id):
        log.warning("non_owner_message", chat_id=message.chat.id)
        return
    log.info("message_received", chat_id=message.chat.id, text=message.text)
    try:
        orchestrator = get_orchestrator()
        response = await orchestrator.handle(message.text or "")
    except Exception as exc:
        log.error("orchestrator_failed", error=str(exc))
        await message.answer("Something broke on my end. Try again in a sec.")
        return
    if response.text:
        await message.answer(response.text)
