"""Proactive messaging rules.

Pure helpers for deciding whether the bot should send a scheduled
proactive message right now. No I/O, no LLM, no Telegram — just decisions
over the owner's settings + the local clock.

Two flavors of proactive:

* **Event-driven** (`threshold_warning`, `goal_celebration`, `weekly_review`)
  fire when the underlying event happens. They respect `proactiveMessages`
  and `quiet_hours` but ignore the frequency cap.

* **Random pings** (`random_checkin`) are scheduled at a random time within
  the next interval derived from `checkinFrequency`, then the LLM picks
  the content. They respect `proactiveMessages` and `quiet_hours` and
  obey the last-sent cooldown.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from typing import Any

VALID_TONES = {"gentle", "bro", "roast", "bestie"}
VALID_FREQUENCIES = {"low", "medium", "high"}

FREQUENCY_MIN_HOURS = {"low": 24, "medium": 12, "high": 6}
FREQUENCY_MAX_HOURS = {"low": 48, "medium": 24, "high": 12}

# Hard ceiling on proactive messages per local day. The owner can tune it
# via settings, but Pedro must never turn into a notification firehose.
DEFAULT_MAX_PER_DAY = 4
MAX_PER_DAY_CEILING = 20

EVENT_DRIVEN_KINDS = {"threshold_warning", "goal_celebration", "weekly_review"}
RANDOM_KINDS = {"random_checkin"}
ALL_KINDS = EVENT_DRIVEN_KINDS | RANDOM_KINDS


@dataclass(frozen=True)
class QuietHours:
    start: time
    end: time

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> "QuietHours":
        return cls(
            start=_parse_hhmm(settings.get("quietHoursStart", "22:00")),
            end=_parse_hhmm(settings.get("quietHoursEnd", "08:00")),
        )

    def contains(self, moment: time) -> bool:
        if self.start == self.end:
            return False
        if self.start < self.end:
            return self.start <= moment < self.end
        return moment >= self.start or moment < self.end


@dataclass(frozen=True)
class OwnerSettings:
    proactive_messages: bool
    tone: str
    checkin_frequency: str
    quiet_hours: QuietHours
    max_per_day: int = DEFAULT_MAX_PER_DAY


def parse_settings(settings: dict[str, Any]) -> OwnerSettings:
    return OwnerSettings(
        proactive_messages=bool(settings.get("proactiveMessages", True)),
        tone=_normalize_tone(settings.get("tone")),
        checkin_frequency=_coalesce(settings.get("checkinFrequency"), "medium", VALID_FREQUENCIES),
        quiet_hours=QuietHours.from_settings(settings),
        max_per_day=_parse_max_per_day(settings.get("maxProactivePerDay")),
    )


def _parse_max_per_day(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return DEFAULT_MAX_PER_DAY
    return max(1, min(parsed, MAX_PER_DAY_CEILING))


def can_send_kind(
    settings: OwnerSettings,
    *,
    kind: str,
    now_local: datetime,
    last_random_at: datetime | None = None,
) -> bool:
    """Per-kind gates.

    `now_local` is the owner's local time (used to check quiet hours).
    `last_random_at` is the last time ANY random_checkin was sent;
    event-driven kinds ignore it.
    """
    if kind not in ALL_KINDS:
        return False
    if not settings.proactive_messages:
        return False
    if settings.quiet_hours.contains(now_local.time()):
        return False
    if kind in EVENT_DRIVEN_KINDS:
        return True
    if kind in RANDOM_KINDS:
        if last_random_at is None:
            return True
        min_hours = FREQUENCY_MIN_HOURS.get(settings.checkin_frequency, 12)
        elapsed_hours = (now_local - last_random_at).total_seconds() / 3600.0
        return elapsed_hours >= min_hours
    return False


def random_window_hours(checkin_frequency: str) -> tuple[int, int]:
    """Return (min, max) hours for the next random check-in."""
    return (
        FREQUENCY_MIN_HOURS.get(checkin_frequency, 12),
        FREQUENCY_MAX_HOURS.get(checkin_frequency, 24),
    )


def _coalesce(value, default, valid):
    if value in valid:
        return value
    return default


def _parse_hhmm(value: Any) -> time:
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        parts = value.split(":")
        if len(parts) >= 2:
            try:
                h, m = int(parts[0]), int(parts[1])
                if 0 <= h < 24 and 0 <= m < 60:
                    return time(hour=h, minute=m)
            except ValueError:
                pass
    return time(22, 0)


def _normalize_tone(value: Any) -> str:
    if value == "bestie":
        return "bro"
    if value in {"gentle", "bro", "roast"}:
        return str(value)
    return "bro"
