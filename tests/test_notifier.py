"""Threshold notification rules.

The failure this guards against is silent and very annoying: if the "already
told them" bookkeeping breaks, a bar sitting at 96% toasts on every poll.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from claude_usage_bar.core.models import ConnectionState, LimitWindow, UsageSnapshot
from claude_usage_bar.ui.notifier import ThresholdNotifier

RESET_A = datetime(2026, 8, 21, 12, 50, tzinfo=timezone.utc)
RESET_B = RESET_A + timedelta(hours=5)


@pytest.fixture
def sent():
    return []


@pytest.fixture
def notifier(sent):
    return ThresholdNotifier(
        lambda title, message: sent.append(title), thresholds=[80, 95], enabled=True
    )


def snapshot(five: float, *, resets_at=RESET_A, state=ConnectionState.OK) -> UsageSnapshot:
    return UsageSnapshot(
        five_hour=LimitWindow("five_hour", "5-hour session", five, resets_at=resets_at),
        seven_day=LimitWindow("seven_day", "Weekly limit", 10.0, resets_at=RESET_B),
        state=state,
    )


def test_quiet_below_the_first_threshold(notifier, sent):
    notifier.check(snapshot(79.0))
    assert sent == []


def test_fires_once_when_a_threshold_is_crossed(notifier, sent):
    notifier.check(snapshot(81.0))
    assert len(sent) == 1


def test_does_not_repeat_within_the_same_window(notifier, sent):
    for percent in (81.0, 83.0, 90.0, 94.0):
        notifier.check(snapshot(percent))
    assert len(sent) == 1


def test_higher_threshold_still_fires_later(notifier, sent):
    notifier.check(snapshot(81.0))
    notifier.check(snapshot(96.0))
    assert len(sent) == 2
    assert "95%" in sent[1]


def test_jumping_past_both_thresholds_notifies_once_at_the_higher_one(notifier, sent):
    notifier.check(snapshot(97.0))
    assert len(sent) == 1
    assert "95%" in sent[0]


def test_window_rollover_rearms_the_thresholds(notifier, sent):
    notifier.check(snapshot(96.0, resets_at=RESET_A))
    notifier.check(snapshot(96.0, resets_at=RESET_B))  # new 5-hour window
    assert len(sent) == 2


def test_disabled_notifier_stays_silent(sent):
    notifier = ThresholdNotifier(
        lambda t, m: sent.append(t), thresholds=[80], enabled=False
    )
    notifier.check(snapshot(99.0))
    assert sent == []


def test_stale_readings_do_not_notify(notifier, sent):
    """A stale 96% may be minutes old; do not raise an alarm on it."""
    notifier.check(snapshot(96.0, state=ConnectionState.STALE))
    assert sent == []


def test_changing_thresholds_rearms_them(notifier, sent):
    notifier.check(snapshot(81.0))
    notifier.configure(thresholds=[70, 80])
    notifier.check(snapshot(81.0))
    assert len(sent) == 2
