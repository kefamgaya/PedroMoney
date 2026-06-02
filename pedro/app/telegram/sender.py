from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from pedro.app.config import Settings, get_settings


def build_bot(settings: Settings | None = None) -> Bot:
    settings = settings or get_settings()
    return Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
