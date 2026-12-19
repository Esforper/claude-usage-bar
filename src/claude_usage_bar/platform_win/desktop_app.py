"""Finds, closes and starts the Claude desktop app.

The account switch itself is in `desktop_swap.py`; this module only deals with
the app: where it is installed, where it keeps its data, which processes are
its own, and how to start it again.

* MSIX install (claude.ai/download, Microsoft Store): found through the package
  manager, started through `shell:AppsFolder\\<family>!<app id>` so it runs with
  its package identity.
* Older per-user install: `%LOCALAPPDATA%\\AnthropicClaude\\claude.exe`.

Closing follows blackrowan-studio/claude-account-switcher (MIT): Claude hides
to the tray instead of quitting, so a polite close is followed by a force-close
of its processes and of the Claude Code sessions it runs from its data folder.
A Claude Code CLI installed elsewhere is never touched.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import desktop_swap, processes

log = logging.getLogger(__name__)

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200

GRACE_SECONDS = 2.0
FORCE_ROUNDS = 5


class DesktopAppError(Exception):
    pass


@dataclass(frozen=True)
class Install:
    exe: Path
    family: str | None  # MSIX package family name, None for the older installer
    app_id: str | None

    def data_dir(self) -> Path | None:
        return desktop_swap.find_data_dir(desktop_swap.data_dir_candidates(self.family))

    def launch_args(self) -> list[str]:
        if self.family and self.app_id:
            return ["explorer.exe", f"shell:AppsFolder\\{self.family}!{self.app_id}"]
        return [str(self.exe)]


_cache: Install | None = None


def _squirrel() -> Install | None:
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return None
    exe = Path(base) / "AnthropicClaude" / "claude.exe"
    return Install(exe, None, None) if exe.is_file() else None


def _msix() -> Install | None:
    """WindowsApps cannot be listed, so ask the package manager."""
    script = (
        "$p = Get-AppxPackage -Name 'Claude' | Select-Object -First 1; if ($p) {"
        " $m = Get-AppxPackageManifest -Package $p;"
        " $id = @($m.Package.Applications.Application.Id)[0];"
        " $p.InstallLocation; $p.PackageFamilyName; $id }"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("Get-AppxPackage failed: %s", exc)
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    exe = Path(lines[0]) / "app" / "Claude.exe"
    if not exe.is_file():
        return None
    return Install(exe, lines[1], lines[2] if len(lines) > 2 else None)


def find_install() -> Install | None:
    global _cache
    if _cache is not None and _cache.exe.is_file():
        return _cache
    _cache = _msix() or _squirrel()
    return _cache


def _code_root(data_dir: Path) -> str:
    return str(data_dir / "claude-code").lower() + "\\"


def app_pids(data_dir: Path) -> list[int]:
    """The desktop app's processes and the Claude Code it runs from `data_dir`."""
    root = _code_root(data_dir)
    return [
        pid
        for pid, path in processes.claude_processes()
        if processes.is_desktop_app(path) or (path and path.lower().startswith(root))
    ]


def code_session_pids(data_dir: Path) -> list[int]:
    """Claude Code sessions running inside the desktop app: a switch stops them."""
    root = _code_root(data_dir)
    found = processes.claude_processes()
    return [pid for pid, path in found if path and path.lower().startswith(root)]


def close(data_dir: Path) -> None:
    """Close the desktop app completely. Raises DesktopAppError if it stays."""
    pids = app_pids(data_dir)
    if not pids:
        return
    log.info("closing Claude desktop (%d processes)", len(pids))
    for pid in pids:  # WM_CLOSE first; Claude usually only hides to the tray
        subprocess.run(
            ["taskkill.exe", "/PID", str(pid)],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
        )
    deadline = time.monotonic() + GRACE_SECONDS
    while app_pids(data_dir) and time.monotonic() < deadline:
        time.sleep(0.25)
    for _ in range(FORCE_ROUNDS):
        left = app_pids(data_dir)
        if not left:
            break
        processes.terminate(left)
        until = time.monotonic() + 3
        while app_pids(data_dir) and time.monotonic() < until:
            time.sleep(0.2)
    if app_pids(data_dir):
        raise DesktopAppError("Claude desktop did not close")


def start(install: Install) -> None:
    try:
        subprocess.Popen(  # fixed exe, no shell
            install.launch_args(),
            close_fds=True,
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
        )
    except OSError as exc:
        raise DesktopAppError(f"could not start the desktop app: {exc}") from exc
