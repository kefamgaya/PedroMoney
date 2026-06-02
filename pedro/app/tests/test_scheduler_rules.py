"""Tests for scheduler rules (quiet hours, frequency caps, kind gates)."""

from __future__ import annotations

import os
from datetime import datetime, time

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.scheduler.rules import (
    EVENT_DRIVEN_KINDS,
    FREQUENCY_MIN_HOURS,
    RANDOM_KINDS,
    QuietHours,
    can_send_kind,
    parse_settings,
    random_window_hours,
)


def test_quiet_hours_contains_basic_window() -> None:
    qh = QuietHours(start=time(22, 0), end=time(8, 0))
    assert qh.contains(time(23, 0)) is True
    assert qh.contains(time(2, 30)) is True
    assert qh.contains(time(8, 0)) is False
    assert qh.contains(time(12, 0)) is False
    assert qh.contains(time(21, 59)) is False


def test_quiet_hours_contains_day_window() -> None:
    qh = QuietHours(start=time(9, 0), end=time(17, 0))
    assert qh.contains(time(10, 0)) is True
    assert qh.contains(time(17, 0)) is False
    assert qh.contains(time(8, 59)) is False


def test_quiet_hours_zero_window_returns_false() -> None:
    qh = QuietHours(start=time(0, 0), end=time(0, 0))
    assert qh.contains(time(12, 0)) is False


def test_quiet_hours_from_settings_parses_strings() -> None:
    qh = QuietHours.from_settings({"quietHoursStart": "21:30", "quietHoursEnd": "06:45"})
    assert qh.start == time(21, 30)
    assert qh.end == time(6, 45)


def test_quiet_hours_from_settings_falls_back_on_garbage() -> None:
    qh = QuietHours.from_settings({"quietHoursStart": "garbage", "quietHoursEnd": None})
    assert qh.start == time(22, 0)
    assert qh.end == time(22, 0)


def test_parse_settings_defaults_and_coercion() -> None:
    s = parse_settings({})
    assert s.proactive_messages is True
    assert s.tone == "bestie"
    assert s.checkin_frequency == "medium"
    assert s.quiet_hours.start == time(22, 0)


def test_parse_settings_rejects_unknown_tone() -> None:
    s = parse_settings({"tone": "shouty"})
    assert s.tone == "bestie"


def test_parse_settings_rejects_unknown_frequency() -> None:
    s = parse_settings({"checkinFrequency": "hype"})
    assert s.checkin_frequency == "medium"


def test_can_send_kind_random_checkin_first_time_allows() -> None:
    s = parse_settings({})
    now = datetime(2026, 6, 1, 12, 0)
    assert can_send_kind(s, kind="random_checkin", now_local=now, last_random_at=None) is True


def test_can_send_kind_random_checkin_recent_blocks() -> None:
    s = parse_settings({"checkinFrequency": "low"})
    now = datetime(2026, 6, 1, 12, 0)
    last = datetime(2026, 6, 1, 11, 0)
    assert FREQUENCY_MIN_HOURS["low"] == 24
    assert can_send_kind(s, kind="random_checkin", now_local=now, last_random_at=last) is False


def test_can_send_kind_random_checkin_after_window_allows() -> None:
    s = parse_settings({"checkinFrequency": "low"})
    now = datetime(2026, 6, 2, 12, 0)
    last = datetime(2026, 6, 1, 11, 0)
    assert can_send_kind(s, kind="random_checkin", now_local=now, last_random_at=last) is True


def test_can_send_kind_event_driven_ignores_last_random() -> None:
    s = parse_settings({"checkinFrequency": "low"})
    now = datetime(2026, 6, 1, 12, 0)
    last = datetime(2026, 6, 1, 11, 59)
    for kind in EVENT_DRIVEN_KINDS:
        assert can_send_kind(s, kind=kind, now_local=now, last_random_at=last) is True


def test_can_send_kind_event_driven_respects_quiet_hours() -> None:
    s = parse_settings({})
    now = datetime(2026, 6, 1, 23, 0)
    for kind in EVENT_DRIVEN_KINDS:
        assert can_send_kind(s, kind=kind, now_local=now) is False


def test_can_send_kind_disabled_blocks_everything() -> None:
    s = parse_settings({"proactiveMessages": False})
    now = datetime(2026, 6, 1, 12, 0)
    for kind in EVENT_DRIVEN_KINDS | RANDOM_KINDS:
        assert can_send_kind(s, kind=kind, now_local=now) is False


def test_can_send_kind_unknown_kind_returns_false() -> None:
    s = parse_settings({})
    now = datetime(2026, 6, 1, 12, 0)
    assert can_send_kind(s, kind="something_weird", now_local=now) is False


def test_random_window_hours_uses_frequency() -> None:
    assert random_window_hours("low") == (24, 48)
    assert random_window_hours("medium") == (12, 24)
    assert random_window_hours("high") == (6, 12)


def test_random_window_hours_unknown_frequency_defaults() -> None:
    assert random_window_hours("hype") == (12, 24)
