"""Talks to Anthropic's OAuth usage endpoint and turns the reply into a
`UsageSnapshot`.

The endpoint is undocumented, so the parser is deliberately forgiving: unknown
keys are ignored, missing keys fall back to a second source, and a shape change
degrades the bar to STALE instead of crashing it.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import UTC, datetime

from ..i18n import t
from .models import ConnectionState, LimitWindow, UsageSnapshot

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
OAUTH_BETA = "oauth-2025-04-20"
USER_AGENT = "claude-usage-bar/1.0"

#: Per-model weekly windows Anthropic may report. Only non-null ones are shown.
#: The value is the untranslated suffix; the "Weekly" half is translated at use.
EXTRA_WINDOWS = {
    "seven_day_opus": "Opus",
    "seven_day_sonnet": "Sonnet",
    "seven_day_oauth_apps": "Apps",
    "seven_day_cowork": "Cowork",
}


def _weekly_label(suffix: str) -> str:
    """"Weekly · Opus". Model names are brand names and stay untranslated."""
    return f"{t('Weekly')} · {t(suffix) if suffix in ('Apps', 'overall') else suffix}"


class UsageError(Exception):
    pass


class AuthError(UsageError):
    """Token rejected. Needs a renewal or a fresh login."""


class RateLimited(UsageError):
    def __init__(self, retry_after: float | None) -> None:
        super().__init__("rate limited")
        self.retry_after = retry_after


class NetworkError(UsageError):
    pass


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _percent(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(0.0, min(100.0, float(value)))


def _window_from_block(payload: dict, key: str, label: str) -> LimitWindow | None:
    block = payload.get(key)
    if not isinstance(block, dict):
        return None
    percent = _percent(block.get("utilization"))
    if percent is None:
        return None
    return LimitWindow(
        key=key,
        label=label,
        percent=percent,
        resets_at=_parse_time(block.get("resets_at")),
    )


def _window_from_limits(payload: dict, kind: str, key: str, label: str) -> LimitWindow | None:
    """Second source: the flat `limits[]` array, used when the block is absent."""
    limits = payload.get("limits")
    if not isinstance(limits, list):
        return None
    for entry in limits:
        if not isinstance(entry, dict) or entry.get("kind") != kind:
            continue
        percent = _percent(entry.get("percent"))
        if percent is None:
            continue
        return LimitWindow(
            key=key,
            label=label,
            percent=percent,
            resets_at=_parse_time(entry.get("resets_at")),
            is_active=bool(entry.get("is_active")),
        )
    return None


def _scoped_windows(payload: dict) -> list[LimitWindow]:
    """Per-model weekly windows reported inside `limits[]` as `weekly_scoped`."""
    out: list[LimitWindow] = []
    limits = payload.get("limits")
    if not isinstance(limits, list):
        return out
    for entry in limits:
        if not isinstance(entry, dict) or entry.get("kind") != "weekly_scoped":
            continue
        percent = _percent(entry.get("percent"))
        if percent is None or percent <= 0:
            continue  # a 0% scoped window is noise, not information
        scope = entry.get("scope") or {}
        model = None
        if isinstance(scope, dict):
            model = (scope.get("model") or {}).get("display_name")
        out.append(
            LimitWindow(
                key=f"weekly_scoped:{model or 'other'}",
                label=_weekly_label(model) if model else _weekly_label("overall"),
                percent=percent,
                resets_at=_parse_time(entry.get("resets_at")),
                is_active=bool(entry.get("is_active")),
            )
        )
    return out


def parse_snapshot(payload: dict, plan: str | None = None) -> UsageSnapshot:
    """Build a snapshot, preferring the typed blocks and falling back to limits[]."""
    session_label = t("5-hour session")
    weekly_label = t("Weekly limit")
    five = _window_from_block(payload, "five_hour", session_label) or _window_from_limits(
        payload, "session", "five_hour", session_label
    )
    seven = _window_from_block(payload, "seven_day", weekly_label) or _window_from_limits(
        payload, "weekly_all", "seven_day", weekly_label
    )
    if five is None or seven is None:
        raise UsageError("response carries no 5-hour/weekly limit")

    extras = [
        window
        for key, suffix in EXTRA_WINDOWS.items()
        if (window := _window_from_block(payload, key, _weekly_label(suffix))) is not None
    ]
    extras.extend(_scoped_windows(payload))

    return UsageSnapshot(
        five_hour=five,
        seven_day=seven,
        extras=tuple(extras),
        plan=plan,
        fetched_at=datetime.now(UTC),
        state=ConnectionState.OK,
    )


def fetch_usage(access_token: str, *, timeout: float = 15.0) -> dict:
    """GET the raw usage payload. Raises AuthError / RateLimited / NetworkError."""
    request = urllib.request.Request(
        USAGE_URL,
        method="GET",
        headers={
            "Authorization": f"Bearer {access_token}",
            "anthropic-beta": OAUTH_BETA,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise AuthError(f"token reddedildi (HTTP {exc.code})") from exc
        if exc.code == 429:
            header = exc.headers.get("Retry-After") if exc.headers else None
            try:
                retry_after = float(header) if header else None
            except (TypeError, ValueError):
                retry_after = None
            raise RateLimited(retry_after) from exc
        raise NetworkError(f"unexpected response (HTTP {exc.code})") from exc
    except json.JSONDecodeError as exc:
        raise UsageError(f"response is not JSON: {exc}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NetworkError(f"could not connect: {exc}") from exc
