"""Drives the polling loop: schedules fetches, backs off on failure, and keeps
the last good reading so the bar never goes blank.

The HTTP call runs on a thread pool; only the resulting signal touches the UI
thread. A file watcher on `.credentials.json` means a token Claude Code renews
is picked up the moment it lands, instead of at the next tick.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from .credentials import (
    CredentialsError,
    CredentialStore,
    NoCredentials,
    RefreshFailed,
    TokenExpired,
)
from .models import ConnectionState, UsageSnapshot
from .usage_client import (
    AuthError,
    NetworkError,
    RateLimited,
    UsageError,
    fetch_usage,
    parse_snapshot,
)

log = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 300.0
IDLE_INTERVAL_SECONDS = 300.0
JITTER_RATIO = 0.1


@dataclass
class PollResult:
    snapshot: UsageSnapshot | None
    state: ConnectionState
    error: str | None = None
    retry_after: float | None = None
    #: Which store the result came from; a reading for an account the user has
    #: just switched away from must not land on the bar.
    generation: int = 0


class _TaskSignals(QObject):
    done = Signal(object)  # PollResult


class PollTask(QRunnable):
    """One fetch attempt. Runs off the UI thread; reports back via a signal.

    `before` runs first on the same worker thread - the account store uses it to
    mirror Claude Code's session without blocking the UI on file or network I/O.
    """

    def __init__(
        self,
        store: CredentialStore,
        *,
        before: Callable[[], object] | None = None,
        generation: int = 0,
    ) -> None:
        super().__init__()
        self.store = store
        self.before = before
        self.generation = generation
        self.signals = _TaskSignals()
        # Qt deleting the runnable would take `signals` with it, and a queued
        # emit that has not been delivered yet is then silently dropped. The
        # owner holds the reference and releases it once the result lands.
        self.setAutoDelete(False)

    def run(self) -> None:
        if self.before is not None:
            try:
                self.before()
            except Exception:
                log.exception("pre-poll hook failed")
        result = poll_once(self.store)
        result.generation = self.generation
        self.signals.done.emit(result)


def poll_once(store: CredentialStore) -> PollResult:
    """Renew if needed, fetch, parse - every failure mapped to a state."""
    try:
        creds = store.ensure_fresh()
    except NoCredentials as exc:
        return PollResult(None, ConnectionState.NO_CREDENTIALS, str(exc))
    except TokenExpired as exc:
        return PollResult(None, ConnectionState.AUTH_EXPIRED, str(exc))
    except RefreshFailed as exc:
        return PollResult(None, ConnectionState.AUTH_EXPIRED, f"token renewal failed: {exc}")
    except CredentialsError as exc:
        return PollResult(None, ConnectionState.AUTH_EXPIRED, str(exc))

    try:
        payload = fetch_usage(creds.access_token)
        snapshot = parse_snapshot(payload, creds.plan_label)
    except AuthError as exc:
        return PollResult(None, ConnectionState.AUTH_EXPIRED, str(exc))
    except RateLimited as exc:
        return PollResult(None, ConnectionState.OFFLINE, str(exc), exc.retry_after)
    except NetworkError as exc:
        return PollResult(None, ConnectionState.OFFLINE, str(exc))
    except UsageError as exc:
        return PollResult(None, ConnectionState.STALE, f"unreadable response: {exc}")
    except Exception as exc:
        log.exception("unexpected poll error")
        return PollResult(None, ConnectionState.STALE, str(exc))

    return PollResult(snapshot, ConnectionState.OK)


class UsagePoller(QObject):
    """Emits `snapshot_ready` on every tick, success or failure."""

    snapshot_ready = Signal(object)  # UsageSnapshot

    def __init__(
        self,
        store: CredentialStore,
        *,
        interval_seconds: float = 30.0,
        before_poll: Callable[[], object] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.before_poll = before_poll
        self.base_interval = float(interval_seconds)
        self._idle = False
        self._failures = 0
        self._in_flight = False
        self._generation = 0
        self._task: PollTask | None = None  # keeps the signal object alive
        self._last_good: UsageSnapshot | None = None
        self._last_problem: tuple[ConnectionState, str | None] | None = None
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh_now)

    # ------------------------------------------------------------------ state

    @property
    def last_snapshot(self) -> UsageSnapshot | None:
        return self._last_good

    def set_idle(self, idle: bool) -> None:
        """Slow the loop right down while the bar is hidden or covered."""
        if idle != self._idle:
            self._idle = idle
            log.debug("poller idle=%s", idle)
            self._reschedule()

    def set_interval(self, seconds: float) -> None:
        self.base_interval = max(5.0, float(seconds))
        self._reschedule()

    # ----------------------------------------------------------------- control

    def start(self) -> None:
        self.refresh_now()

    def stop(self) -> None:
        self._timer.stop()

    def refresh_now(self) -> None:
        if self._in_flight:
            return
        self._in_flight = True
        self._timer.stop()
        task = PollTask(self.store, before=self.before_poll, generation=self._generation)
        task.signals.done.connect(self._on_result)
        self._task = task
        self._pool.start(task)

    def set_store(self, store: CredentialStore) -> None:
        """Show another account. Its numbers start from scratch, never from the
        previous account's last reading."""
        if store is self.store:
            return
        self.store = store
        self._generation += 1
        self._failures = 0
        self._last_good = None
        self._last_problem = None
        self.refresh_now()  # a poll still in flight re-polls once it lands

    # ----------------------------------------------------------------- results

    def _on_result(self, result: PollResult) -> None:
        self._in_flight = False
        self._task = None
        if result.generation != self._generation:
            self.refresh_now()  # answered for the account we just left
            return

        if result.state is ConnectionState.OK and result.snapshot is not None:
            if self._failures:
                log.info("usage fetch recovered after %d failure(s)", self._failures)
            self._failures = 0
            self._last_problem = None
            self._last_good = result.snapshot
            self.snapshot_ready.emit(result.snapshot)
        else:
            self._failures += 1
            # Log each distinct problem once rather than on every retry, so the
            # file says why the bar is blank without filling up with repeats.
            problem = (result.state, result.error)
            if problem != self._last_problem:
                self._last_problem = problem
                log.warning("usage fetch failed (%s): %s", result.state.value, result.error)
            self.snapshot_ready.emit(self._degrade(result))

        self._reschedule(result.retry_after)

    def _degrade(self, result: PollResult) -> UsageSnapshot:
        """Keep showing the last numbers when we can, dimmed rather than blank."""
        hard = result.state in (ConnectionState.NO_CREDENTIALS, ConnectionState.AUTH_EXPIRED)
        if self._last_good is not None and not hard:
            return self._last_good.with_state(ConnectionState.STALE, result.error)
        if self._last_good is not None:
            return self._last_good.with_state(result.state, result.error)
        return UsageSnapshot.empty(result.state, result.error)

    def _reschedule(self, retry_after: float | None = None) -> None:
        if self._idle:
            delay = IDLE_INTERVAL_SECONDS
        elif retry_after:
            delay = max(retry_after, self.base_interval)
        elif self._failures:
            delay = min(self.base_interval * (2 ** min(self._failures, 5)), MAX_BACKOFF_SECONDS)
        else:
            delay = self.base_interval
        delay *= 1.0 + random.uniform(-JITTER_RATIO, JITTER_RATIO)
        self._timer.start(int(delay * 1000))
