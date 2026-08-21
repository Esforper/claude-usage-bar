from __future__ import annotations

from datetime import datetime, timedelta, timezone

from claude_usage_bar.core.models import (
    ConnectionState,
    LimitWindow,
    Severity,
    UsageSnapshot,
    humanize_age,
    humanize_delta,
)

NOW = datetime(2026, 8, 21, 9, 0, tzinfo=timezone.utc)


def test_humanize_delta():
    assert humanize_delta(timedelta(days=3, hours=8)) == "3d 8h"
    assert humanize_delta(timedelta(hours=2, minutes=14)) == "2h 14m"
    assert humanize_delta(timedelta(minutes=47)) == "47m"
    assert humanize_delta(timedelta(seconds=20)) == "soon"
    assert humanize_delta(timedelta(seconds=-5)) == "soon"


def test_humanize_age():
    assert humanize_age(timedelta(seconds=2)) == "just now"
    assert humanize_age(timedelta(seconds=12)) == "12s ago"
    assert humanize_age(timedelta(minutes=3)) == "3m ago"
    assert humanize_age(timedelta(hours=2)) == "2h ago"


def test_severity_thresholds():
    assert LimitWindow("k", "l", 59.9).severity is Severity.NORMAL
    assert LimitWindow("k", "l", 60.0).severity is Severity.WARNING
    assert LimitWindow("k", "l", 84.9).severity is Severity.WARNING
    assert LimitWindow("k", "l", 85.0).severity is Severity.CRITICAL


def test_each_window_keeps_its_own_severity():
    """The bar colours the two windows independently: a 5-hour window in the red
    must not make a comfortable weekly window look alarming."""
    snapshot = UsageSnapshot(
        five_hour=LimitWindow("five_hour", "5s", 90.0),
        seven_day=LimitWindow("seven_day", "7g", 10.0),
    )
    assert snapshot.five_hour.severity is Severity.CRITICAL
    assert snapshot.seven_day.severity is Severity.NORMAL


def test_reset_text_switches_format_past_a_day():
    soon = LimitWindow("k", "l", 10.0, resets_at=NOW + timedelta(hours=2, minutes=14))
    assert soon.reset_text(NOW).startswith("2h 14m · ")

    far = LimitWindow("k", "l", 10.0, resets_at=NOW + timedelta(days=3, hours=8))
    assert "3d 8h" in far.reset_text(NOW)


def test_empty_snapshot_is_marked_as_having_no_data():
    """The UI keys off this to show a dash instead of a misleading 0%."""
    snapshot = UsageSnapshot.empty(ConnectionState.OFFLINE, "no connection")
    assert snapshot.has_data is False
    assert snapshot.is_usable is False
    assert snapshot.error == "no connection"


def test_with_state_keeps_the_numbers_and_the_data_flag():
    original = UsageSnapshot(
        five_hour=LimitWindow("five_hour", "5s", 52.0),
        seven_day=LimitWindow("seven_day", "7g", 39.0),
        plan="Claude Max 5x",
    )
    stale = original.with_state(ConnectionState.STALE, "no network")

    assert stale.five_hour.percent == 52.0
    assert stale.plan == "Claude Max 5x"
    assert stale.has_data is True
    assert stale.is_usable is True
    assert stale.fetched_at == original.fetched_at  # age must keep counting up
