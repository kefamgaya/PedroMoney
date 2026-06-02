"""Send a scheduled message through aiogram with retry + status updates.

For event-driven kinds (threshold_warning, goal_celebration, weekly_review)
we use deterministic templates — the data is structured and templated
copy reads cleaner.

For `random_checkin` we call the LLM at dispatch time with the enqueued
context. The LLM picks the message; the safety net still runs.

If a row is due but the owner is in quiet hours, the dispatcher reschedules
it forward by a few hours instead of sending.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Protocol

from pedro.app.agent.safety import enforce_never_target, sanitize
from pedro.app.appwrite.repositories import ScheduledMessagesRepository
from pedro.app.logging_config import get_logger
from pedro.app.scheduler.enqueue import (
    MAX_ATTEMPTS,
    mark_failed,
    mark_sent,
    parse_payload,
)
from pedro.app.scheduler.generators import (
    goal_celebration,
    llm_checkin,
    threshold_warning,
    weekly_review,
)
from pedro.app.scheduler.rules import can_send_kind, parse_settings

log = get_logger("pedro.scheduler.dispatcher")

QUIET_HOURS_RESCHEDULE_HOURS = 4


class _BotLike(Protocol):
    async def send_message(
        self, chat_id: int, text: str, **kwargs: Any
    ) -> Any: ...


class _LLM(Protocol):
    async def chat(
        self, messages: list[dict[str, str]], **kwargs: Any
    ) -> str: ...


SendFn = Callable[[int, str], Awaitable[Any]]


class MessageDispatcher:
    def __init__(
        self,
        *,
        bot: _BotLike,
        repo: ScheduledMessagesRepository,
        chat_id: int,
        llm: _LLM | None = None,
        settings_provider: Callable[[], dict[str, Any]] | None = None,
        send: SendFn | None = None,
    ) -> None:
        self._bot = bot
        self._repo = repo
        self._chat_id = chat_id
        self._llm = llm
        self._settings_provider = settings_provider or (lambda: {})
        self._send = send or self._default_send

    async def dispatch(self, doc: dict[str, Any]) -> str:
        """Process one scheduled message. Returns the final status."""
        doc_id = doc.get("$id") or doc.get("id")
        kind = doc.get("kind", "")
        payload = parse_payload(doc)
        attempts = int(doc.get("attempts", 0))

        if kind == "random_checkin":
            return await self._dispatch_checkin(doc_id, kind, payload, attempts)
        return await self._dispatch_template(doc_id, kind, payload, attempts)

    async def _dispatch_checkin(
        self,
        doc_id: str,
        kind: str,
        payload: dict[str, Any],
        attempts: int,
    ) -> str:
        settings = self._settings_provider() or {}
        parsed = parse_settings(settings)
        now_local = datetime.now(timezone.utc).astimezone(
            self._owner_tz_from_settings(settings)
        )
        if not can_send_kind(parsed, kind="random_checkin", now_local=now_local):
            await self._repo.update(
                doc_id,
                {
                    "status": "pending",
                    "scheduledFor": (
                        datetime.now(timezone.utc)
                        + timedelta(hours=QUIET_HOURS_RESCHEDULE_HOURS)
                    ).isoformat(),
                },
            )
            return "pending"
        if self._llm is None:
            await mark_failed(self._repo, doc_id, error="llm not configured", requeue=False)
            return "failed"
        try:
            text = await llm_checkin(self._llm, context=payload.get("context", {}), tone=parsed.tone)
        except Exception as exc:
            log.warning("dispatch.checkin_llm_failed", error=str(exc))
            await mark_failed(self._repo, doc_id, error=str(exc), requeue=True)
            return "pending"
        if not text:
            await mark_failed(self._repo, doc_id, error="empty checkin", requeue=False)
            return "failed"
        try:
            await self._send(self._chat_id, text)
        except Exception as exc:
            log.warning("dispatch.send_failed", kind=kind, error=str(exc))
            new_attempts = attempts + 1
            requeue = new_attempts < MAX_ATTEMPTS
            await mark_failed(self._repo, doc_id, error=str(exc), requeue=requeue)
            return "pending" if requeue else "failed"
        await mark_sent(self._repo, doc_id)
        log.info("dispatch.sent", kind=kind, doc_id=doc_id)
        return "sent"

    async def _dispatch_template(
        self,
        doc_id: str,
        kind: str,
        payload: dict[str, Any],
        attempts: int,
    ) -> str:
        try:
            text = _render_template(kind, payload)
        except Exception as exc:
            log.warning("dispatch.render_failed", kind=kind, error=str(exc))
            await mark_failed(self._repo, doc_id, error=f"render: {exc}", requeue=False)
            return "failed"
        if not text:
            await mark_failed(self._repo, doc_id, error="empty text", requeue=False)
            return "failed"
        try:
            await self._send(self._chat_id, text)
        except Exception as exc:
            log.warning("dispatch.send_failed", kind=kind, error=str(exc))
            new_attempts = attempts + 1
            requeue = new_attempts < MAX_ATTEMPTS
            await mark_failed(self._repo, doc_id, error=str(exc), requeue=requeue)
            return "pending" if requeue else "failed"
        await mark_sent(self._repo, doc_id)
        log.info("dispatch.sent", kind=kind, doc_id=doc_id)
        return "sent"

    async def _default_send(self, chat_id: int, text: str) -> None:
        await self._bot.send_message(chat_id=chat_id, text=text)

    @staticmethod
    def _owner_tz_from_settings(settings: dict[str, Any]):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        name = (settings.get("owner") or {}).get("timezone") if isinstance(
            settings.get("owner"), dict
        ) else None
        if not name:
            name = settings.get("timezone")
        if not name:
            return ZoneInfo("UTC")
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError:
            return ZoneInfo("UTC")


def _render_template(kind: str, payload: dict[str, Any]) -> str:
    tone = payload.get("tone", "bestie")
    if kind == "threshold_warning":
        return threshold_warning(
            budget_status=payload.get("budget_status", {}), tone=tone
        )
    if kind == "goal_celebration":
        return goal_celebration(goal=payload.get("goal", {}), tone=tone)
    if kind == "weekly_review":
        return weekly_review(
            summary=payload.get("summary", {}),
            tone=tone,
            owner_name=payload.get("owner_name"),
        )
    return ""


def render_template_text(kind: str, payload: dict[str, Any]) -> str:
    text = _render_template(kind, payload)
    if not text:
        return ""
    return enforce_never_target(sanitize(text))


__all__ = ["MessageDispatcher", "render_template_text"]
