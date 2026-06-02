"""Periodic proactive plan runner.

Loads owner + finance context, calls `build_proactive_plan()`, and
enqueues each item as a `scheduled_messages` row. Idempotent: duplicate
keys (budget id, goal id, ISO week) are skipped while a row with the
same dedup key is still pending.

Intended to be called from `SchedulerEngine` on a slower cadence than
the dispatch tick (default 5 min) so we don't burn Appwrite reads every
minute but still react quickly when budgets flip into warning state.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pedro.app.appwrite.repositories import (
    ConversationEventsRepository,
    GoalsRepository,
    MemoriesRepository,
    OwnerProfileRepository,
    ScheduledMessagesRepository,
    SettingsRepository,
    TransactionsRepository,
)
from pedro.app.appwrite.ids import COLLECTION_OWNER_PROFILE
from pedro.app.logging_config import get_logger
from pedro.app.scheduler.enqueue import enqueue
from pedro.app.scheduler.plan import build_proactive_plan

if TYPE_CHECKING:
    from pedro.app.finance.budgets import BudgetsService
    from pedro.app.finance.goals import GoalsService

log = get_logger("pedro.scheduler.runner")

RECENT_TX_DAYS = 14
RECENT_TX_LIMIT = 10
RECENT_EVENTS_LIMIT = 5
RECENT_MEMORIES_LIMIT = 5


class ProactivePlanRunner:
    def __init__(
        self,
        *,
        scheduled_repo: ScheduledMessagesRepository,
        owner_repo: OwnerProfileRepository,
        settings_repo: SettingsRepository,
        budgets_service: "BudgetsService",
        goals_service: "GoalsService",
        tx_repo: TransactionsRepository,
        memories_repo: MemoriesRepository,
        events_repo: ConversationEventsRepository,
    ) -> None:
        self._scheduled = scheduled_repo
        self._owner = owner_repo
        self._settings = settings_repo
        self._budgets = budgets_service
        self._goals = goals_service
        self._tx = tx_repo
        self._memories = memories_repo
        self._events = events_repo

    async def run_once(self, now_utc: datetime | None = None) -> int:
        """Load context, build plan, enqueue due items. Returns count."""
        now_utc = now_utc or datetime.now(timezone.utc)
        try:
            ctx = await self._load_context(now_utc)
        except Exception as exc:
            log.warning("plan_runner.load_failed", error=str(exc))
            return 0

        try:
            plan = build_proactive_plan(**ctx)
        except Exception as exc:
            log.warning("plan_runner.build_failed", error=str(exc))
            return 0

        existing_keys = await self._existing_dedup_keys(now_utc)
        enqueued = 0
        for kind, payload, run_at in plan:
            key = self._dedup_key(kind, payload, now_utc=now_utc)
            if key is not None and key in existing_keys:
                continue
            try:
                await enqueue(self._scheduled, kind=kind, payload=payload, run_at=run_at)
            except Exception as exc:
                log.warning(
                    "plan_runner.enqueue_failed",
                    kind=kind,
                    run_at=run_at.isoformat(),
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                continue
            if key is not None:
                existing_keys.add(key)
            enqueued += 1
            log.info("plan_runner.enqueued", kind=kind, run_at=run_at.isoformat())
        return enqueued

    async def _load_context(self, now_utc: datetime) -> dict[str, Any]:
        owner = await self._owner_doc()
        settings = await self._safe(self._settings.get_default, default={}) or {}
        tz = self._resolve_tz(owner, settings)
        owner_name = (owner or {}).get("displayName") if owner else None

        try:
            active_budgets = await self._budgets.get_statuses_for_active()
        except Exception:
            active_budgets = []
        try:
            active_goals = await self._goal_statuses_to_goals()
        except Exception:
            active_goals = []
        try:
            recent_transactions = await self._recent_transactions(now_utc)
        except Exception:
            recent_transactions = []
        try:
            memories = await self._memories.top_recent(limit=RECENT_MEMORIES_LIMIT)
        except Exception:
            memories = []
        last_user_messages = await self._last_user_messages()

        return {
            "now_utc": now_utc,
            "owner_tz": tz,
            "owner": {"displayName": owner_name, "timezone": (owner or {}).get("timezone")}
            if owner
            else None,
            "settings": settings,
            "active_budgets": active_budgets,
            "active_goals": active_goals,
            "recent_transactions": recent_transactions,
            "memories": memories,
            "last_user_messages": last_user_messages,
            "last_random_at": await self._last_random_at(),
        }

    async def _goal_statuses_to_goals(self) -> list[dict]:
        """Extract raw goal docs from goal-status dicts (plan expects raw shape)."""
        statuses = await self._goals.get_statuses_for_active()
        out: list[dict] = []
        for s in statuses:
            g = s.get("goal")
            if isinstance(g, dict):
                out.append(g)
        return out

    async def _owner_doc(self) -> dict[str, Any] | None:
        try:
            docs = await self._owner._db.list_documents(
                database_id=self._owner._db_id,
                collection_id=COLLECTION_OWNER_PROFILE,
                queries=[],
            )
            items = docs.get("documents", [])
            if not items:
                return None
            return items[0]
        except Exception:
            return None

    async def _recent_transactions(self, now_utc: datetime) -> list[dict]:
        start = (now_utc - timedelta(days=RECENT_TX_DAYS)).astimezone(timezone.utc)
        txs = await self._tx.list_in_range(
            start.isoformat(), now_utc.isoformat()
        )
        return txs[:RECENT_TX_LIMIT]

    async def _last_user_messages(self) -> list[str]:
        try:
            events = await self._events.list(
                queries=[],
            )
        except Exception:
            return []
        out: list[str] = []
        for e in events[:RECENT_EVENTS_LIMIT]:
            msg = e.get("userMessage")
            if isinstance(msg, str) and msg.strip():
                out.append(msg.strip())
        return out

    async def _last_random_at(self) -> datetime | None:
        try:
            from appwrite.query import Query

            docs = await self._scheduled.list(
                queries=[
                    Query.equal("kind", "random_checkin"),
                    Query.equal("status", "sent"),
                ]
            )
        except Exception:
            return None
        latest: datetime | None = None
        for d in docs:
            sent = d.get("sentAt")
            if not sent:
                continue
            try:
                ts = datetime.fromisoformat(sent.replace("Z", "+00:00"))
            except ValueError:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if latest is None or ts > latest:
                latest = ts
        return latest

    async def _existing_dedup_keys(self, now_utc: datetime) -> set[str]:
        keys: set[str] = set()
        try:
            from appwrite.query import Query

            pending = await self._scheduled.list(
                queries=[Query.equal("status", "pending")]
            )
        except Exception:
            return keys
        for d in pending:
            kind = d.get("kind", "")
            payload = d.get("payload")
            parsed: dict[str, Any] = {}
            if isinstance(payload, str):
                import json

                try:
                    parsed = json.loads(payload)
                except ValueError:
                    parsed = {}
            elif isinstance(payload, dict):
                parsed = payload
            key = self._dedup_key(kind, parsed, now_utc=now_utc)
            if key is not None:
                keys.add(key)
        return keys

    @staticmethod
    def _dedup_key(
        kind: str, payload: dict[str, Any], *, now_utc: datetime | None
    ) -> str | None:
        if kind == "threshold_warning":
            budget = (payload.get("budget_status") or {}).get("budget") or {}
            bid = budget.get("$id") or budget.get("id") or budget.get("name")
            return f"threshold_warning:{bid}" if bid else None
        if kind == "goal_celebration":
            goal = payload.get("goal") or {}
            gid = goal.get("$id") or goal.get("id") or goal.get("name")
            return f"goal_celebration:{gid}" if gid else None
        if kind == "weekly_review":
            if now_utc is None:
                return "weekly_review:unknown"
            iso_year, iso_week, _ = now_utc.astimezone(timezone.utc).isocalendar()
            return f"weekly_review:{iso_year}-W{iso_week:02d}"
        if kind == "random_checkin":
            return None
        return None

    @staticmethod
    def _resolve_tz(
        owner: dict[str, Any] | None, settings: dict[str, Any]
    ) -> ZoneInfo:
        name = (owner or {}).get("timezone") if owner else None
        if not name:
            name = settings.get("timezone") if isinstance(settings, dict) else None
        if not name:
            return ZoneInfo("UTC")
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError:
            return ZoneInfo("UTC")

    @staticmethod
    async def _safe(coro_factory, *, default):
        try:
            return await coro_factory()
        except Exception:
            return default


__all__ = ["ProactivePlanRunner", "RECENT_TX_DAYS"]
