"""Threshold toasts.

Each threshold fires at most once per limit window. The window is identified by
its `resets_at`, so when the 5-hour window rolls over the flags clear
themselves - without that, a 30-second poll at 96% would toast twice a minute.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from PySide6.QtCore import QObject

from ..core.models import ConnectionState, LimitWindow, UsageSnapshot
from ..i18n import percent as percent_text
from ..i18n import t

log = logging.getLogger(__name__)


@dataclass
class _WindowFlags:
    resets_at: datetime | None = None
    fired: set[int] = field(default_factory=set)

    def rollover(self, resets_at: datetime | None) -> None:
        if resets_at != self.resets_at:
            self.resets_at = resets_at
            self.fired.clear()


class ThresholdNotifier(QObject):
    def __init__(
        self,
        notify,
        *,
        thresholds: list[int],
        enabled: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._notify = notify
        self.thresholds = sorted(thresholds)
        self.enabled = enabled
        self._flags: dict[str, _WindowFlags] = {}

    def configure(
        self, *, thresholds: list[int] | None = None, enabled: bool | None = None
    ) -> None:
        if thresholds is not None:
            self.thresholds = sorted(thresholds)
            # New thresholds should be able to fire for the current window.
            for flags in self._flags.values():
                flags.fired.clear()
        if enabled is not None:
            self.enabled = enabled

    def check(self, snapshot: UsageSnapshot) -> None:
        if not self.enabled or snapshot.state is not ConnectionState.OK:
            return
        for window in (snapshot.five_hour, snapshot.seven_day):
            self._check_window(window)

    def _check_window(self, window: LimitWindow) -> None:
        flags = self._flags.setdefault(window.key, _WindowFlags())
        flags.rollover(window.resets_at)

        crossed = [t for t in self.thresholds if window.percent >= t and t not in flags.fired]
        if not crossed:
            return
        highest = max(crossed)
        flags.fired.update(crossed)

        title = f"Claude {window.label.lower()} {percent_text(highest)}"
        message = t(
            "Usage {percent}. Resets: {when}",
            percent=percent_text(window.percent),
            when=window.reset_text(),
        )
        log.info("notification: %s", title)
        self._notify(title, message)
