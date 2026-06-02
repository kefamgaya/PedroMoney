"""Scheduler engine.

A single asyncio background task that wakes up on a tick interval, asks
the `scheduled_messages` collection for due rows, and dispatches each via
`MessageDispatcher`. Cancellation, errors, and backpressure are
deliberately simple — the engine is allowed to skip ticks if the previous
one ran long.

If a `ProactivePlanRunner` is provided, the engine also runs the planner
on a slower cadence (default 5 min) to enqueue new proactive items.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, TYPE_CHECKING

from pedro.app.appwrite.repositories import ScheduledMessagesRepository
from pedro.app.logging_config import get_logger
from pedro.app.scheduler.dispatcher import MessageDispatcher

if TYPE_CHECKING:
    from pedro.app.scheduler.runner import ProactivePlanRunner

log = get_logger("pedro.scheduler.engine")

DEFAULT_TICK_SECONDS = 60
DEFAULT_PLAN_INTERVAL_SECONDS = 300


class SchedulerEngine:
    def __init__(
        self,
        *,
        repo: ScheduledMessagesRepository,
        dispatcher: MessageDispatcher,
        tick_seconds: int = DEFAULT_TICK_SECONDS,
        plan_runner: "ProactivePlanRunner | None" = None,
        plan_interval_seconds: int = DEFAULT_PLAN_INTERVAL_SECONDS,
    ) -> None:
        self._repo = repo
        self._dispatcher = dispatcher
        self._tick = max(5, int(tick_seconds))
        self._plan_runner = plan_runner
        self._plan_interval = max(30, int(plan_interval_seconds))
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.last_run_at: datetime | None = None
        self.last_plan_run_at: datetime | None = None
        self.dispatched_count: int = 0
        self.failed_count: int = 0
        self.enqueued_count: int = 0

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="pedro-scheduler")
        log.info(
            "scheduler.started",
            tick_seconds=self._tick,
            plan_interval_seconds=self._plan_interval if self._plan_runner else None,
        )

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop.set()
        try:
            await asyncio.wait_for(self._task, timeout=5.0)
        except asyncio.TimeoutError:
            self._task.cancel()
        self._task = None
        log.info("scheduler.stopped")

    async def tick_once(self) -> int:
        """Run one dispatch cycle. Returns number of docs handled."""
        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            docs = await self._repo.list_due(now_iso)
        except Exception as exc:
            log.warning("scheduler.list_due_failed", error=str(exc))
            return 0
        self.last_run_at = datetime.now(timezone.utc)
        if not docs:
            return 0
        handled = 0
        for doc in docs:
            try:
                status = await self._dispatcher.dispatch(doc)
            except Exception as exc:
                log.warning("scheduler.dispatch_error", error=str(exc))
                self.failed_count += 1
                continue
            handled += 1
            if status == "sent":
                self.dispatched_count += 1
            elif status == "failed":
                self.failed_count += 1
        return handled

    async def plan_once(self) -> int:
        """Run one plan cycle. Returns number of items enqueued."""
        if self._plan_runner is None:
            return 0
        try:
            count = await self._plan_runner.run_once()
        except Exception as exc:
            log.warning("scheduler.plan_error", error=str(exc))
            return 0
        self.last_plan_run_at = datetime.now(timezone.utc)
        self.enqueued_count += count
        return count

    def _plan_due(self, now: datetime) -> bool:
        if self._plan_runner is None:
            return False
        if self.last_plan_run_at is None:
            return True
        return (now - self.last_plan_run_at) >= timedelta(seconds=self._plan_interval)

    async def _run(self) -> None:
        while not self._stop.is_set():
            now = datetime.now(timezone.utc)
            try:
                await self.tick_once()
            except Exception as exc:
                log.warning("scheduler.tick_error", error=str(exc))
            if self._plan_due(now):
                await self.plan_once()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._tick)
            except asyncio.TimeoutError:
                continue


__all__ = [
    "SchedulerEngine",
    "DEFAULT_TICK_SECONDS",
    "DEFAULT_PLAN_INTERVAL_SECONDS",
]
