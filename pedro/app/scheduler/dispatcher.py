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

import inspect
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
from pedro.app.scheduler.rules import (
    ALL_KINDS,
    FREQUENCY_MIN_HOURS,
    OwnerSettings,
    parse_settings,
)

log = get_logger("pedro.scheduler.dispatcher")

QUIET_HOURS_RESCHEDULE_HOURS = 4

# Weighted topics for random check-ins: Pedro is a full assistant, so most
# pings are about the owner's life, not their wallet.
CHECKIN_FOCUS_CHOICES = ("personal", "mixed", "finance")
CHECKIN_FOCUS_WEIGHTS = (0.45, 0.30, 0.25)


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

    async def _load_settings(self) -> dict[str, Any]:
        """Resolve the settings provider, sync or async."""
        try:
            result = self._settings_provider()
            if inspect.isawaitable(result):
                result = await result
            return result or {}
        except Exception as exc:
            log.warning("dispatch.settings_load_failed", error=str(exc))
            return {}

    async def dispatch(self, doc: dict[str, Any]) -> str:
        """Process one scheduled message. Returns the final status."""
        doc_id = doc.get("$id") or doc.get("id")
        kind = doc.get("kind", "")
        payload = parse_payload(doc)
        attempts = int(doc.get("attempts", 0))

        settings = await self._load_settings()
        parsed = parse_settings(settings)
        now_local = datetime.now(timezone.utc).astimezone(
            self._owner_tz_from_settings(settings)
        )

        if kind in ALL_KINDS:
            gate = await self._proactive_gate(doc_id, kind, parsed, now_local)
            if gate is not None:
                return gate

        if kind == "random_checkin":
            return await self._dispatch_checkin(doc_id, kind, payload, attempts, parsed)
        return await self._dispatch_template(doc_id, kind, payload, attempts)

    async def _proactive_gate(
        self,
        doc_id: str,
        kind: str,
        parsed: OwnerSettings,
        now_local: datetime,
    ) -> str | None:
        """Shared gates for every proactive kind. Returns a status when the
        message must not go out right now, None when it may proceed."""
        if not parsed.proactive_messages:
            await self._repo.update(doc_id, {"status": "cancelled"})
            log.info("dispatch.cancelled_proactive_disabled", kind=kind, doc_id=doc_id)
            return "cancelled"
        if parsed.quiet_hours.contains(now_local.time()):
            await self._reschedule(doc_id, hours=QUIET_HOURS_RESCHEDULE_HOURS)
            return "pending"
        sent_today = await self._sent_count_since(_local_day_start_utc(now_local))
        if sent_today >= parsed.max_per_day:
            await self._reschedule_to(doc_id, _next_morning_utc(now_local))
            log.info(
                "dispatch.daily_cap_hit",
                kind=kind,
                doc_id=doc_id,
                sent_today=sent_today,
                cap=parsed.max_per_day,
            )
            return "pending"
        if kind == "random_checkin":
            min_hours = FREQUENCY_MIN_HOURS.get(parsed.checkin_frequency, 12)
            last = await self._last_sent_at(kind="random_checkin")
            if last is not None:
                elapsed = datetime.now(timezone.utc) - last
                if elapsed < timedelta(hours=min_hours):
                    await self._reschedule_to(doc_id, last + timedelta(hours=min_hours))
                    return "pending"
        return None

    async def _reschedule(self, doc_id: str, *, hours: int) -> None:
        await self._reschedule_to(
            doc_id, datetime.now(timezone.utc) + timedelta(hours=hours)
        )

    async def _reschedule_to(self, doc_id: str, when_utc: datetime) -> None:
        await self._repo.update(
            doc_id,
            {"status": "pending", "scheduledFor": when_utc.isoformat()},
        )

    async def _sent_count_since(self, cutoff_utc: datetime) -> int:
        from appwrite.query import Query

        try:
            rows = await self._repo.list_all(
                queries=[
                    Query.equal("status", "sent"),
                    Query.greater_than_equal("sentAt", cutoff_utc.isoformat()),
                ]
            )
        except Exception as exc:
            log.warning("dispatch.sent_count_failed", error=str(exc))
            return 0
        return len(rows)

    async def _last_sent_at(self, *, kind: str) -> datetime | None:
        from appwrite.query import Query

        try:
            rows = await self._repo.list_all(
                queries=[Query.equal("kind", kind), Query.equal("status", "sent")]
            )
        except Exception as exc:
            log.warning("dispatch.last_sent_lookup_failed", error=str(exc))
            return None
        latest: datetime | None = None
        for row in rows:
            raw = row.get("sentAt")
            if not raw:
                continue
            try:
                ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if latest is None or ts > latest:
                latest = ts
        return latest

    async def _dispatch_checkin(
        self,
        doc_id: str,
        kind: str,
        payload: dict[str, Any],
        attempts: int,
        parsed: OwnerSettings,
    ) -> str:
        if self._llm is None:
            await mark_failed(self._repo, doc_id, error="llm not configured", requeue=False)
            return "failed"
        import random

        focus = random.choices(CHECKIN_FOCUS_CHOICES, weights=CHECKIN_FOCUS_WEIGHTS, k=1)[0]
        try:
            text = await llm_checkin(
                self._llm,
                context=payload.get("context", {}),
                tone=parsed.tone,
                focus=focus,
            )
        except Exception as exc:
            log.warning("dispatch.checkin_llm_failed", error=str(exc))
            await mark_failed(self._repo, doc_id, error=str(exc), requeue=True)
            return "pending"
        if text:
            text = enforce_never_target(sanitize(text))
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
            text = render_template_text(kind, payload)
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
            # Project default — quiet hours evaluated in UTC would shift
            # the owner's night window by three hours.
            return ZoneInfo("Africa/Dar_es_Salaam")
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError:
            return ZoneInfo("Africa/Dar_es_Salaam")


def _local_day_start_utc(now_local: datetime) -> datetime:
    day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return day_start.astimezone(timezone.utc)


def _next_morning_utc(now_local: datetime, *, hour: int = 9) -> datetime:
    morning = now_local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if morning <= now_local:
        morning += timedelta(days=1)
    return morning.astimezone(timezone.utc)


def _render_template(kind: str, payload: dict[str, Any]) -> str:
    tone = payload.get("tone", "bro")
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
