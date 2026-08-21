"""Single-instance guard. A named mutex is checked before any window exists, so
a second launch exits immediately instead of stacking a duplicate bar on the
taskbar.
"""

from __future__ import annotations

import ctypes
import logging

from ._win import ERROR_ALREADY_EXISTS, kernel32

log = logging.getLogger(__name__)

MUTEX_NAME = "Local\\ClaudeUsageBar.SingleInstance"


class SingleInstance:
    """Hold the returned object for the process lifetime."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self.name = name
        self._handle = None
        self.already_running = False

    def acquire(self) -> bool:
        """True if we are the only instance."""
        self._handle = kernel32.CreateMutexW(None, True, self.name)
        if not self._handle:
            log.warning("could not create the mutex: %s", ctypes.get_last_error())
            return True  # do not block startup over a mutex failure
        self.already_running = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        return not self.already_running

    def release(self) -> None:
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None
