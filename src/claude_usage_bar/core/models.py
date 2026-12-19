"""Data model for a usage reading. No Qt, no Win32 - plain Python only."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from ..i18n import t


class Severity(StrEnum):
    NORMAL = "normal"
    WARNING = "warning"
    CRITICAL = "critical"


class ConnectionState(StrEnum):
    """What the UI should render. The bar always shows one of these."""

    OK = "ok"
    STALE = "stale"  # fetch failed but we still hold a previous reading
    AUTH_EXPIRED = "auth_expired"  # token past expiry and could not be renewed
    NO_CREDENTIALS = "no_credentials"  # Claude Code never logged in here
    OFFLINE = "offline"  # no network


#: Percent thresholds at which the bar changes colour.
WARNING_AT = 60.0
CRITICAL_AT = 85.0


def humanize_delta(delta: timedelta) -> str:
    """Short duration: '3d 8h', '2h 14m', '47m', 'soon'.

    Two units at most. A reset three days out does not become more useful for
    knowing the minutes, and the bar's tooltip has no room for them.
    """
    total = int(delta.total_seconds())
    if total <= 0:
        return t("soon")
    day, hour, minute = t("unit.day"), t("unit.hour"), t("unit.minute")
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days}{day} {hours}{hour}" if hours else f"{days}{day}"
    if hours:
        return f"{hours}{hour} {minutes}{minute}" if minutes else f"{hours}{hour}"
    if minutes:
        return f"{minutes}{minute}"
    return t("soon")


def humanize_age(delta: timedelta) -> str:
    """'How long ago': 'just now', '12s ago', '3m ago', '2h ago'."""
    total = int(delta.total_seconds())
    if total < 5:
        return t("just now")
    if total < 60:
        return t("{n}s ago", n=total)
    if total < 3600:
        return t("{n}m ago", n=total // 60)
    if total < 86400:
        return t("{n}h ago", n=total // 3600)
    return t("{n}d ago", n=total // 86400)


#: Monday-first, matching `datetime.weekday()`.
_WEEKDAY_KEYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


@dataclass(frozen=True)
class LimitWindow:
    """One rate-limit window (5-hour session, 7-day, per-model 7-day, ...)."""

    key: str
    label: str
    percent: float
    resets_at: datetime | None = None
    is_active: bool = False

    @property
    def severity(self) -> Severity:
        if self.percent >= CRITICAL_AT:
            return Severity.CRITICAL
        if self.percent >= WARNING_AT:
            return Severity.WARNING
        return Severity.NORMAL

    @property
    def fraction(self) -> float:
        """Percent clamped to 0..1 for drawing."""
        return max(0.0, min(1.0, self.percent / 100.0))

    @property
    def length(self) -> timedelta | None:
        """How long the window runs: 5 hours, or a week for every 7-day window."""
        if self.key == "five_hour":
            return timedelta(hours=5)
        if self.key.startswith("seven_day"):
            return timedelta(days=7)
        return None

    def elapsed_fraction(self, now: datetime | None = None) -> float | None:
        """How far through the window we are, 0..1; None without a reset time.

        Drawn as a marker on the bar, as Claude's own usage page does: usage to
        the right of the marker is running ahead of an even pace.
        """
        length = self.length
        if self.resets_at is None or length is None:
            return None
        now = now or datetime.now(UTC)
        start = self.resets_at - length
        return max(0.0, min(1.0, (now - start) / length))

    def elapsed_text(self, now: datetime | None = None) -> str | None:
        """'53m / 5h' for the 5-hour window, 'day 5/7' for a weekly one."""
        fraction = self.elapsed_fraction(now)
        length = self.length
        if fraction is None or length is None:
            return None
        if length <= timedelta(hours=5):
            elapsed = humanize_delta(length * fraction) if fraction > 0 else "0"
            return t("{elapsed} / 5h", elapsed=elapsed)
        day = min(7, int(fraction * 7) + 1)
        return t("day {n}/7", n=day)

    def time_to_reset(self, now: datetime | None = None) -> timedelta | None:
        if self.resets_at is None:
            return None
        now = now or datetime.now(UTC)
        return self.resets_at - now

    def reset_text(self, now: datetime | None = None) -> str:
        """'2h 14m · 15:49', or 'Mon 22:59 · 3d 8h' once it is over a day out.

        Past a day the wall-clock time alone is ambiguous, so the weekday leads.
        """
        if self.resets_at is None:
            return t("no reset info")
        delta = self.time_to_reset(now)
        local = self.resets_at.astimezone()
        clock = local.strftime("%H:%M")
        if delta is not None and delta.total_seconds() > 86400:
            day = t(_WEEKDAY_KEYS[local.weekday()])
            return f"{day} {clock} · {humanize_delta(delta)}"
        return f"{humanize_delta(delta)} · {clock}"

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "percent": self.percent,
            "resets_at": self.resets_at.isoformat() if self.resets_at else None,
            "is_active": self.is_active,
        }

    @staticmethod
    def from_dict(data: dict) -> LimitWindow:
        resets = data.get("resets_at")
        return LimitWindow(
            key=str(data["key"]),
            label=str(data["label"]),
            percent=float(data["percent"]),
            resets_at=datetime.fromisoformat(resets) if resets else None,
            is_active=bool(data.get("is_active")),
        )

    def rolled_over(self, now: datetime) -> LimitWindow:
        """A window whose reset has passed has started over at zero."""
        if self.resets_at is None or self.resets_at > now:
            return self
        return LimitWindow(self.key, self.label, 0.0, None, self.is_active)


@dataclass(frozen=True)
class UsageSnapshot:
    """A complete reading. `state` tells the UI how much to trust it."""

    five_hour: LimitWindow
    seven_day: LimitWindow
    extras: tuple[LimitWindow, ...] = ()
    plan: str | None = None
    fetched_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    state: ConnectionState = ConnectionState.OK
    error: str | None = None

    #: False before the first successful reading. The UI must show a dash rather
    #: than 0%, which would read as "you have used nothing".
    has_data: bool = True

    @property
    def is_usable(self) -> bool:
        """True when the numbers mean something (fresh or merely stale)."""
        return self.state in (ConnectionState.OK, ConnectionState.STALE)

    def age(self, now: datetime | None = None) -> timedelta:
        return (now or datetime.now(UTC)) - self.fetched_at

    def with_state(self, state: ConnectionState, error: str | None = None) -> UsageSnapshot:
        """Re-label an existing reading, e.g. OK -> STALE after a failed poll."""
        return UsageSnapshot(
            five_hour=self.five_hour,
            seven_day=self.seven_day,
            extras=self.extras,
            plan=self.plan,
            fetched_at=self.fetched_at,
            state=state,
            error=error,
            has_data=self.has_data,
        )

    # ------------------------------------------------------------ persistence

    def to_dict(self) -> dict:
        return {
            "five_hour": self.five_hour.to_dict(),
            "seven_day": self.seven_day.to_dict(),
            "extras": [w.to_dict() for w in self.extras],
            "plan": self.plan,
            "fetched_at": self.fetched_at.isoformat(),
        }

    @staticmethod
    def from_cache(data: dict, now: datetime | None = None) -> UsageSnapshot | None:
        """A saved reading, brought forward: windows that have reset since are
        zero again. Marked STALE so the bar dims it until a fresh one lands.
        None if the data is unreadable - a cache must never break startup."""
        now = now or datetime.now(UTC)
        try:
            return UsageSnapshot(
                five_hour=LimitWindow.from_dict(data["five_hour"]).rolled_over(now),
                seven_day=LimitWindow.from_dict(data["seven_day"]).rolled_over(now),
                extras=tuple(
                    LimitWindow.from_dict(w).rolled_over(now) for w in data.get("extras", [])
                ),
                plan=data.get("plan"),
                fetched_at=datetime.fromisoformat(data["fetched_at"]),
                state=ConnectionState.STALE,
                error=t("last known values"),
            )
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def empty(state: ConnectionState, error: str | None = None) -> UsageSnapshot:
        """Placeholder shown before the first successful poll, or on hard failure."""
        return UsageSnapshot(
            five_hour=LimitWindow("five_hour", t("5-hour session"), 0.0),
            seven_day=LimitWindow("seven_day", t("Weekly limit"), 0.0),
            state=state,
            error=error,
            has_data=False,
        )
