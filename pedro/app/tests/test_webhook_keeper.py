"""Tests for Telegram webhook auto-registration."""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.telegram.webhook_keeper import (
    ALLOWED_UPDATES,
    ensure_webhook,
    expected_webhook_url,
    run_webhook_keeper,
)


class _FakeBot:
    def __init__(self, current_url: str = "", fail_info: bool = False) -> None:
        self.current_url = current_url
        self.fail_info = fail_info
        self.set_calls: list[dict] = []

    async def get_webhook_info(self):
        if self.fail_info:
            raise RuntimeError("telegram 502")
        return SimpleNamespace(url=self.current_url)

    async def set_webhook(self, url: str, **kwargs):
        self.set_calls.append({"url": url, **kwargs})
        self.current_url = url
        return True


def test_expected_url_prefers_explicit_setting() -> None:
    settings = SimpleNamespace(
        telegram_webhook_url="https://bot.example.com/hook",
        coolify_url="https://agent.example.com",
    )
    assert expected_webhook_url(settings) == "https://bot.example.com/hook"


def test_expected_url_derives_from_coolify_url() -> None:
    settings = SimpleNamespace(
        telegram_webhook_url="", coolify_url="https://agent.kepha14.dev/"
    )
    assert expected_webhook_url(settings) == "https://agent.kepha14.dev/api/webhook"


def test_expected_url_empty_when_nothing_configured() -> None:
    settings = SimpleNamespace(telegram_webhook_url="", coolify_url="")
    assert expected_webhook_url(settings) == ""


def test_expected_url_uses_first_of_comma_separated_domains() -> None:
    settings = SimpleNamespace(
        telegram_webhook_url="",
        coolify_url="https://agent.kepha14.dev,https://alt.kepha14.dev",
    )
    assert expected_webhook_url(settings) == "https://agent.kepha14.dev/api/webhook"


def test_ensure_webhook_registers_when_url_differs() -> None:
    async def run() -> None:
        bot = _FakeBot(current_url="https://old.example.com/api/webhook")
        changed = await ensure_webhook(
            bot, url="https://new.example.com/api/webhook", secret="s3cret"
        )
        assert changed is True
        assert len(bot.set_calls) == 1
        call = bot.set_calls[0]
        assert call["url"] == "https://new.example.com/api/webhook"
        assert call["secret_token"] == "s3cret"
        assert call["allowed_updates"] == ALLOWED_UPDATES

    asyncio.run(run())


def test_ensure_webhook_registers_when_unset() -> None:
    async def run() -> None:
        bot = _FakeBot(current_url="")
        changed = await ensure_webhook(
            bot, url="https://agent.kepha14.dev/api/webhook", secret="s"
        )
        assert changed is True
        assert bot.current_url == "https://agent.kepha14.dev/api/webhook"

    asyncio.run(run())


def test_ensure_webhook_skips_when_already_registered() -> None:
    async def run() -> None:
        bot = _FakeBot(current_url="https://agent.kepha14.dev/api/webhook")
        changed = await ensure_webhook(
            bot, url="https://agent.kepha14.dev/api/webhook", secret="s"
        )
        assert changed is False
        assert bot.set_calls == []

    asyncio.run(run())


def test_keeper_registers_immediately_and_survives_errors() -> None:
    async def run() -> None:
        bot = _FakeBot(current_url="", fail_info=True)
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_webhook_keeper(
                bot,
                url="https://agent.kepha14.dev/api/webhook",
                secret="s",
                interval_seconds=60,
                stop_event=stop,
            )
        )
        # First check fails (telegram 502) — the keeper must not crash.
        await asyncio.sleep(0.05)
        assert not task.done()
        stop.set()
        await asyncio.wait_for(task, timeout=2.0)

    asyncio.run(run())


def test_keeper_registers_on_first_tick() -> None:
    async def run() -> None:
        bot = _FakeBot(current_url="")
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_webhook_keeper(
                bot,
                url="https://agent.kepha14.dev/api/webhook",
                secret="s",
                interval_seconds=60,
                stop_event=stop,
            )
        )
        await asyncio.sleep(0.05)
        assert bot.current_url == "https://agent.kepha14.dev/api/webhook"
        stop.set()
        await asyncio.wait_for(task, timeout=2.0)

    asyncio.run(run())
