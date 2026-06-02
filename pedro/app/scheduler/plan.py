"""Decide which proactive messages to enqueue based on current state.

Pure plan function. Returns `(kind, payload, run_at_utc)` tuples that
the caller should enqueue.

Random check-ins are scheduled at a random time in the next window so
the bot doesn't ping at a fixed hour. The LLM picks the message
content at dispatch time using the `context` payload we enqueue here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from pedro.app.scheduler.cron import next_random_checkin, next_weekly_review
from pedro.app.scheduler.rules import (
    can_send_kind,
    parse_settings,
    random_window_hours,
)


def build_proactive_plan(
    *,
    now_utc: datetime,
    owner_tz: ZoneInfo,
    owner: dict[str, Any] | None,
    settings: dict[str, Any],
    active_budgets: list[dict],
    active_goals: list[dict],
    recent_transactions: list[dict],
    memories: list[dict],
    last_user_messages: list[str] | None = None,
    last_random_at: datetime | None = None,
) -> list[tuple[str, dict[str, Any], datetime]]:
    """Return (kind, payload, run_at_utc) for each proactive to enqueue.

    `now_utc` is the current UTC moment. `can_send_kind` checks against
    the owner's local time.
    """
    parsed = parse_settings(settings)
    out: list[tuple[str, dict[str, Any], datetime]] = []
    owner_name = (owner or {}).get("displayName")
    now_local = now_utc.astimezone(owner_tz)

    context_payload: dict[str, Any] = {
        "owner": {"displayName": owner_name} if owner_name else None,
        "now": now_utc.isoformat(),
        "memories": memories,
        "active_budgets": active_budgets,
        "active_goals": active_goals,
        "recent_transactions": recent_transactions,
        "last_user_messages": last_user_messages or [],
        "tone": parsed.tone,
    }

    if can_send_kind(parsed, kind="random_checkin", now_local=now_local, last_random_at=last_random_at):
        lo, hi = random_window_hours(parsed.checkin_frequency)
        run_at = next_random_checkin(
            now_utc, owner_tz=owner_tz, min_hours=lo, max_hours=hi
        )
        out.append(("random_checkin", {"context": context_payload, "tone": parsed.tone}, run_at))

    for s in active_budgets:
        if not (s.get("warning") or s.get("hard_limit")):
            continue
        if not can_send_kind(parsed, kind="threshold_warning", now_local=now_local):
            continue
        out.append(
            (
                "threshold_warning",
                {"budget_status": s, "tone": parsed.tone},
                now_utc,
            )
        )
        break

    celebrated = _check_goals(active_goals)
    for g in celebrated:
        if not can_send_kind(parsed, kind="goal_celebration", now_local=now_local):
            continue
        out.append(("goal_celebration", {"goal": g, "tone": parsed.tone}, now_utc))

    if can_send_kind(parsed, kind="weekly_review", now_local=now_local):
        review_day = settings.get("weeklyReviewDay", "Sunday")
        day_token = review_day[:3].lower()
        run_at = next_weekly_review(now_utc, owner_tz=owner_tz, day=day_token)
        out.append(
            (
                "weekly_review",
                {
                    "summary": {
                        "total_income": 0,
                        "total_expenses": 0,
                        "net": 0,
                        "goals": active_goals,
                    },
                    "owner_name": owner_name,
                    "tone": parsed.tone,
                },
                run_at,
            )
        )

    return out


def _check_goals(active_goals: list[dict]) -> list[dict]:
    out: list[dict] = []
    for g in active_goals:
        if g.get("status") == "active":
            target = int(g.get("targetAmount", 0))
            current = int(g.get("currentAmount", 0))
            if target > 0 and current >= target:
                out.append(g)
    return out


__all__ = ["build_proactive_plan"]
