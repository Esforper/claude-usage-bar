"""Answers one question for the credential store: is Claude Code running?

If it is, it owns token renewal and we keep our hands off. Enumerating with
Toolhelp32 avoids both a psutil dependency and the console window `tasklist`
would flash on screen.
"""

from __future__ import annotations

import ctypes
import logging
import time

from ._win import (
    PROCESSENTRY32W,
    TH32CS_SNAPPROCESS,
    kernel32,
)

log = logging.getLogger(__name__)

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

#: Claude Code appears as `claude.exe`; its background workers are node processes
#: which we deliberately do not match - too many unrelated node apps exist.
CLAUDE_PROCESS_NAMES = {"claude.exe"}

_CACHE_SECONDS = 2.0
_cache: tuple[float, bool] | None = None


def _running_process_names() -> set[str]:
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        return set()
    names: set[str] = set()
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return names
        while True:
            names.add(entry.szExeFile.lower())
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return names


def is_claude_code_running() -> bool:
    """Cached for a couple of seconds - the poller may ask repeatedly."""
    global _cache
    now = time.monotonic()
    if _cache and now - _cache[0] < _CACHE_SECONDS:
        return _cache[1]
    try:
        running = bool(CLAUDE_PROCESS_NAMES & _running_process_names())
    except Exception as exc:  # noqa: BLE001
        # Failing closed (assume it IS running) is the safe answer: it only ever
        # makes us skip a renewal we could have done, never steal one.
        log.debug("process scan failed: %s", exc)
        running = True
    _cache = (now, running)
    return running
