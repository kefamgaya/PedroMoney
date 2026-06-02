"""Compute the next run time for each proactive message kind.

All times are computed in the owner's local timezone then converted to UTC
for storage. The owner timezone is read from the profile (or falls back
to the value in the `settings` dict, or UTC).

`next_random_checkin` picks a uniform random time in the next
[min_hours, max_hours] window. The dispatcher still checks quiet hours
at send time and reschedules if the picked moment is in a quiet window.
"""

from __future__ import annotations

import random
from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKLY_REVIEW_DEFAULT_DAY = "sun"


def resolve_timezone(owner: dict[str, Any] | None, settings: dict[str, Any] | None) -> ZoneInfo:
    name = None
    if owner and owner.get("timezone"):
        name = owner["timezone"]
    elif settings and settings.get("timezone"):
        name = settings["timezone"]
    if not name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def next_random_checkin(
    now_utc: datetime,
    *,
    owner_tz: ZoneInfo,
    min_hours: int,
    max_hours: int,
    rng: random.Random | None = None,
) -> datetime:
    """Pick a random time in the next [min_hours, max_hours] window."""
    rng = rng or random.Random()
    lo = max(0, min_hours)
    hi = max(lo, max_hours)
    span = hi - lo
    offset_hours = lo + (rng.random() * span if span else 0.0)
    return now_utc + timedelta(hours=offset_hours)


def next_weekly_review(
    now_utc: datetime,
    *,
    owner_tz: ZoneInfo,
    day: str = WEEKLY_REVIEW_DEFAULT_DAY,
    target_time_local: str = "20:00",
) -> datetime:
    target = _parse_hhmm(target_time_local)
    target_day = WEEKDAY_NAMES.index(day.lower()) if day.lower() in WEEKDAY_NAMES else 6
    local_now = now_utc.astimezone(owner_tz)
    days_ahead = (target_day - local_now.weekday()) % 7
    candidate = local_now.replace(
        hour=target.hour, minute=target.minute, second=0, microsecond=0
    ) + timedelta(days=days_ahead)
    if candidate <= local_now:
        candidate = candidate + timedelta(days=7)
    return candidate.astimezone(timezone.utc)


def _parse_hhmm(value: str) -> time:
    parts = value.split(":")
    h, m = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    return time(hour=h, minute=m)


__all__ = [
    "resolve_timezone",
    "next_random_checkin",
    "next_weekly_review",
]
