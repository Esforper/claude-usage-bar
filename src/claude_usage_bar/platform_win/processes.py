"""Answers one question for the credential store: is Claude Code running?

If it is, it owns token renewal and we keep our hands off. Enumerating with
Toolhelp32 avoids both a psutil dependency and the console window `tasklist`
would flash on screen.

The Claude desktop app is *also* `claude.exe`, and it is open most of the day.
It does not renew Claude Code's token, so counting it as a peer made the bar
wait forever for a renewal that never came. It is told apart by its install
path; the Claude Code binaries the desktop app spawns live elsewhere and still
count.
"""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes

from ._win import (
    PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESS_TERMINATE,
    PROCESSENTRY32W,
    TH32CS_SNAPPROCESS,
    kernel32,
)

log = logging.getLogger(__name__)

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

#: Claude Code appears as `claude.exe`; its background workers are node processes
#: which we deliberately do not match - too many unrelated node apps exist.
CLAUDE_PROCESS_NAMES = {"claude.exe"}

#: Path fragments (lower case) of the Claude *desktop app* executable: the MSIX
#: install under WindowsApps and the Squirrel install under AnthropicClaude.
DESKTOP_APP_MARKERS = ("\\windowsapps\\claude_", "\\anthropicclaude\\")

#: Where the desktop app keeps the Claude Code binaries it runs itself: its
#: classic data folder, and `%LOCALAPPDATA%\\Claude-Data` of newer builds.
DESKTOP_SESSION_MARKERS = (
    "\\roaming\\claude\\claude-code\\",
    "\\claude-data\\",
)

_CACHE_SECONDS = 2.0
_cache: tuple[float, bool] | None = None


def _image_path(pid: int) -> str | None:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        return buf.value
    finally:
        kernel32.CloseHandle(handle)


def is_desktop_app(path: str | None) -> bool:
    """True for the Claude desktop app. An unknown path is not treated as one."""
    if not path:
        return False
    lowered = path.lower()
    return any(marker in lowered for marker in DESKTOP_APP_MARKERS)


def _claude_pids() -> list[int]:
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        return []
    pids: list[int] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return pids
        while True:
            if entry.szExeFile.lower() in CLAUDE_PROCESS_NAMES:
                pids.append(int(entry.th32ProcessID))
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


def claude_processes() -> list[tuple[int, str | None]]:
    """Every `claude.exe` with its image path (None when unreadable)."""
    return [(pid, _image_path(pid)) for pid in _claude_pids()]


def terminate(pids: list[int]) -> int:
    """Force-close these processes. Returns how many were closed."""
    closed = 0
    for pid in pids:
        handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
        if not handle:
            continue
        try:
            if kernel32.TerminateProcess(handle, 1):
                closed += 1
        finally:
            kernel32.CloseHandle(handle)
    return closed


def is_desktop_session(path: str | None) -> bool:
    """Claude Code that the desktop app runs for its own sessions. It is signed
    in by the desktop app, not through `.credentials.json`."""
    if not path:
        return False
    lowered = path.lower()
    return any(marker in lowered for marker in DESKTOP_SESSION_MARKERS)


def terminal_session_pids() -> list[int]:
    """Claude Code started from a terminal - the ones that read `.credentials.json`
    and so keep the old account until they are restarted."""
    pids: list[int] = []
    for pid in _claude_pids():
        path = _image_path(pid)
        if path and not is_desktop_app(path) and not is_desktop_session(path):
            pids.append(pid)
    return pids


def close_terminal_sessions() -> int:
    """Force-close terminal Claude Code sessions. Returns how many were closed."""
    closed = terminate(terminal_session_pids())
    log.info("closed %d terminal Claude Code session(s)", closed)
    return closed


def is_claude_code_running() -> bool:
    """Cached for a couple of seconds - the poller may ask repeatedly."""
    global _cache
    now = time.monotonic()
    if _cache and now - _cache[0] < _CACHE_SECONDS:
        return _cache[1]
    try:
        # A path we cannot read counts as Claude Code: failing closed only ever
        # skips a renewal we could have done, never steals one.
        running = any(not is_desktop_app(_image_path(pid)) for pid in _claude_pids())
    except Exception as exc:  # noqa: BLE001
        log.debug("process scan failed: %s", exc)
        running = True
    _cache = (now, running)
    return running
