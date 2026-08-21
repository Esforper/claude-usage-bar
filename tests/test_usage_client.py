"""Parser tests. The endpoint is undocumented, so these pin down exactly how
much of a shape change the bar can survive.
"""

from __future__ import annotations

import json
from datetime import timezone
from pathlib import Path

import pytest

from claude_usage_bar.core.models import ConnectionState, Severity
from claude_usage_bar.core.usage_client import UsageError, parse_snapshot

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_parses_the_real_payload():
    snapshot = parse_snapshot(load("usage_ok.json"), plan="Claude Max 5x")

    assert snapshot.state is ConnectionState.OK
    assert snapshot.has_data is True
    assert snapshot.plan == "Claude Max 5x"
    assert snapshot.five_hour.percent == 52.0
    assert snapshot.seven_day.percent == 39.0
    assert snapshot.five_hour.resets_at.tzinfo is not None
    assert snapshot.five_hour.resets_at.astimezone(timezone.utc).hour == 12


def test_zero_percent_scoped_window_is_not_shown():
    """A 0% per-model window is noise; it would just add an empty row."""
    snapshot = parse_snapshot(load("usage_ok.json"))
    assert snapshot.extras == ()


def test_falls_back_to_limits_array_when_blocks_disappear():
    snapshot = parse_snapshot(load("usage_limits_only.json"))

    assert snapshot.five_hour.percent == 91.0
    assert snapshot.seven_day.percent == 64.0
    assert snapshot.five_hour.severity is Severity.CRITICAL
    assert snapshot.seven_day.severity is Severity.WARNING


def test_reports_per_model_window_when_it_is_actually_used():
    snapshot = parse_snapshot(load("usage_limits_only.json"))

    assert len(snapshot.extras) == 1
    assert snapshot.extras[0].label == "Weekly · Opus"
    assert snapshot.extras[0].percent == 22.0


def test_unknown_fields_are_ignored():
    payload = load("usage_ok.json")
    payload["brand_new_limit_kind"] = {"utilization": 12.0}
    payload["limits"].append({"kind": "something_new", "percent": 5})

    snapshot = parse_snapshot(payload)
    assert snapshot.five_hour.percent == 52.0


def test_missing_both_sources_is_an_error_not_a_zero():
    with pytest.raises(UsageError):
        parse_snapshot({"extra_usage": {}, "limits": []})


def test_null_utilization_is_not_read_as_zero():
    payload = load("usage_ok.json")
    payload["five_hour"]["utilization"] = None
    payload["limits"] = [entry for entry in payload["limits"] if entry["kind"] != "session"]

    with pytest.raises(UsageError):
        parse_snapshot(payload)


def test_percent_is_clamped():
    payload = load("usage_ok.json")
    payload["five_hour"]["utilization"] = 140.0
    snapshot = parse_snapshot(payload)
    assert snapshot.five_hour.percent == 100.0
    assert snapshot.five_hour.fraction == 1.0


def test_bad_timestamp_degrades_to_none_instead_of_raising():
    payload = load("usage_ok.json")
    payload["five_hour"]["resets_at"] = "not-a-date"
    snapshot = parse_snapshot(payload)
    assert snapshot.five_hour.resets_at is None
    assert snapshot.five_hour.reset_text() == "no reset info"
