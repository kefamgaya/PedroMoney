"""Auto-register the Telegram webhook and keep it registered.

Pedro should never need a manual ``setWebhook`` call: on startup (and
periodically afterwards) the keeper compares Telegram's registered
webhook URL with the expected one and re-registers when they differ —
covering fresh deploys, domain changes, and Telegram-side drops.

The expected URL comes from ``TELEGRAM_WEBHOOK_URL`` when set, otherwise
it's derived from ``COOLIFY_URL`` (injected by the deployment platform)
plus the webhook route.
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from pedro.app.logging_config import get_logger

log = get_logger("pedro.telegram.webhook_keeper")

WEBHOOK_ROUTE = "/api/webhook"
DEFAULT_CHECK_INTERVAL_SECONDS = 1800
ALLOWED_UPDATES = ["message", "edited_message", "callback_query"]


class _BotLike(Protocol):
    async def get_webhook_info(self) -> Any: ...

    async def set_webhook(self, url: str, **kwargs: Any) -> Any: ...


def expected_webhook_url(settings: Any) -> str:
    """Resolve the public webhook URL, or '' when none is configured."""
    explicit = (getattr(settings, "telegram_webhook_url", "") or "").strip()
    if explicit:
        return explicit
    # Coolify sets COOLIFY_URL; with multiple domains it's comma-separated.
    base = (getattr(settings, "coolify_url", "") or "").split(",")[0].strip().rstrip("/")
    if base:
        return f"{base}{WEBHOOK_ROUTE}"
    return ""


async def ensure_webhook(bot: _BotLike, *, url: str, secret: str) -> bool:
    """Register the webhook if Telegram's current URL differs.

    Returns True when a (re-)registration happened, False when the
    webhook was already pointing at ``url``.
    """
    info = await bot.get_webhook_info()
    current = (getattr(info, "url", "") or "").strip()
    if current == url:
        return False
    await bot.set_webhook(
        url,
        secret_token=secret,
        allowed_updates=ALLOWED_UPDATES,
    )
    log.info("webhook.registered", url=url, previous=current or None)
    return True


async def run_webhook_keeper(
    bot: _BotLike,
    *,
    url: str,
    secret: str,
    interval_seconds: int = DEFAULT_CHECK_INTERVAL_SECONDS,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Assert registration immediately, then re-check on an interval.

    Failures (Telegram hiccups, network) are logged and retried on the
    next tick — the keeper must never crash the app.
    """
    stop = stop_event or asyncio.Event()
    interval = max(60, int(interval_seconds))
    while not stop.is_set():
        try:
            await ensure_webhook(bot, url=url, secret=secret)
        except Exception as exc:
            log.warning("webhook.keeper_check_failed", error=str(exc))
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            continue


__all__ = [
    "ALLOWED_UPDATES",
    "DEFAULT_CHECK_INTERVAL_SECONDS",
    "WEBHOOK_ROUTE",
    "ensure_webhook",
    "expected_webhook_url",
    "run_webhook_keeper",
]
