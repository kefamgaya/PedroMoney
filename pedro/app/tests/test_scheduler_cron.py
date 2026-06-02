"""Tests for cron helpers (next run time computation)."""

from __future__ import annotations

import os
import random
from datetime import datetime, timezone

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from zoneinfo import ZoneInfo

from pedro.app.scheduler.cron import (
    next_random_checkin,
    next_weekly_review,
    resolve_timezone,
)

TZ = ZoneInfo("Africa/Dar_es_Salaam")


def test_resolve_timezone_from_owner() -> None:
    tz = resolve_timezone({"timezone": "Africa/Dar_es_Salaam"}, None)
    assert tz == TZ


def test_resolve_timezone_falls_back_to_settings() -> None:
    tz = resolve_timezone(None, {"timezone": "UTC"})
    assert tz == ZoneInfo("UTC")


def test_resolve_timezone_unknown_returns_utc() -> None:
    tz = resolve_timezone({"timezone": "Mars/Olympus_Mons"}, None)
    assert tz == ZoneInfo("UTC")


def test_next_random_checkin_is_within_window() -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    next_ = next_random_checkin(
        now, owner_tz=TZ, min_hours=12, max_hours=24, rng=random.Random(42)
    )
    delta_hours = (next_ - now).total_seconds() / 3600.0
    assert 12.0 <= delta_hours <= 24.0


def test_next_random_checkin_deterministic_with_seed() -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    a = next_random_checkin(now, owner_tz=TZ, min_hours=6, max_hours=12, rng=random.Random(1))
    b = next_random_checkin(now, owner_tz=TZ, min_hours=6, max_hours=12, rng=random.Random(1))
    assert a == b


def test_next_random_checkin_different_seeds_differ() -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    a = next_random_checkin(now, owner_tz=TZ, min_hours=6, max_hours=12, rng=random.Random(1))
    b = next_random_checkin(now, owner_tz=TZ, min_hours=6, max_hours=12, rng=random.Random(2))
    assert a != b


def test_next_random_checkin_zero_window_returns_min() -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    next_ = next_random_checkin(
        now, owner_tz=TZ, min_hours=5, max_hours=5, rng=random.Random(0)
    )
    delta_hours = (next_ - now).total_seconds() / 3600.0
    assert abs(delta_hours - 5.0) < 0.01


def test_next_random_checkin_negative_window_normalized() -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    next_ = next_random_checkin(
        now, owner_tz=TZ, min_hours=-3, max_hours=10, rng=random.Random(0)
    )
    delta_hours = (next_ - now).total_seconds() / 3600.0
    assert delta_hours >= 0.0


def test_next_weekly_review_advances_to_target_day() -> None:
    now = datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc)
    next_ = next_weekly_review(now, owner_tz=TZ, day="sun", target_time_local="20:00")
    local = next_.astimezone(TZ)
    assert local.weekday() == 6
    assert local.hour == 20


def test_next_weekly_review_default_day() -> None:
    now = datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc)
    next_ = next_weekly_review(now, owner_tz=TZ)
    local = next_.astimezone(TZ)
    assert local.weekday() == 6


def test_next_weekly_review_invalid_day_defaults_to_sunday() -> None:
    now = datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc)
    next_ = next_weekly_review(now, owner_tz=TZ, day="funday")
    local = next_.astimezone(TZ)
    assert local.weekday() == 6
