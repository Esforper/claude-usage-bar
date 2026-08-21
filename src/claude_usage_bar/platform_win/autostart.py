"""Start the bar when the user logs in.

A real Windows Service cannot do this job: services run in session 0 and are not
allowed to draw on the desktop. The user-visible behaviour asked for - up at
boot, sitting in the background, closable from the tray - is what a per-user
logon entry gives you.

Registry Run is the default because it needs no elevation. Task Scheduler is
offered as an alternative for its start delay and restart-on-failure options.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import winreg
from pathlib import Path

log = logging.getLogger(__name__)

APP_NAME = "ClaudeUsageBar"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
TASK_NAME = "ClaudeUsageBar"

CREATE_NO_WINDOW = 0x08000000


def project_root() -> Path:
    """Repo root: src/claude_usage_bar/platform_win/autostart.py -> up four."""
    return Path(__file__).resolve().parents[3]


def launch_command() -> str:
    """The command line that starts this app, quoted for the shell.

    Frozen builds point straight at the exe. Running from source goes through
    `run_bar.pyw`, which puts `src/` on sys.path - `pythonw` also keeps a console
    window from flashing at every logon.
    """
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    interpreter = pythonw if pythonw.exists() else exe
    return f'"{interpreter}" "{project_root() / "run_bar.pyw"}"'


# ------------------------------------------------------------------- registry


def is_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_NAME)
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.debug("could not read the autostart entry: %s", exc)
        return False


def enable() -> None:
    command = launch_command()
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
    log.info("autostart enabled: %s", command)


def disable() -> None:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, APP_NAME)
        log.info("autostart disabled")
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("could not disable autostart: %s", exc)


def set_enabled(enabled: bool) -> None:
    enable() if enabled else disable()


# ------------------------------------------------------------- task scheduler


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["schtasks", *args],
        capture_output=True,
        text=True,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )


def task_exists() -> bool:
    return _schtasks("/Query", "/TN", TASK_NAME).returncode == 0


def install_task(delay_seconds: int = 15) -> bool:
    """Logon task with a short delay so the shell finishes drawing the taskbar."""
    result = _schtasks(
        "/Create", "/TN", TASK_NAME,
        "/TR", launch_command(),
        "/SC", "ONLOGON",
        "/RL", "LIMITED",
        "/DELAY", f"0000:{delay_seconds:02d}",
        "/F",
    )
    if result.returncode != 0:
        log.warning("could not create the scheduled task: %s", result.stderr.strip())
        return False
    return True


def remove_task() -> bool:
    return _schtasks("/Delete", "/TN", TASK_NAME, "/F").returncode == 0
