"""Finds the taskbar and works out where the bar is allowed to sit.

Layout on this machine (Windows 11, 1920x1080, 100% scale):

    Shell_TrayWnd                              (0,1032)-(1920,1080)
      Start                                    (0,1032)-(55,1080)
      MSTaskListWClass   app icons             (55,1032)-(455,1080)
      TrayNotifyWnd      clock + tray icons    (1687,1032)-(1920,1080)

The free strip is between the app icons and the notification area, so the bar
anchors to the left edge of TrayNotifyWnd and grows leftwards.
"""

from __future__ import annotations

import ctypes
import logging
from dataclasses import dataclass

from ._win import (
    ABE_BOTTOM,
    ABM_GETTASKBARPOS,
    APPBARDATA,
    GW_CHILD,
    GW_HWNDNEXT,
    shell32,
    user32,
    window_class,
    window_rect,
)

log = logging.getLogger(__name__)

TASKBAR_CLASS = "Shell_TrayWnd"
TRAY_NOTIFY_CLASS = "TrayNotifyWnd"
TASK_LIST_CLASS = "MSTaskListWClass"

MIN_BAR_WIDTH = 120

#: Logical pixels kept clear at the taskbar's top and bottom edge.
#:
#: The shell paints a 1px separator along the top of the taskbar. Our canvas is
#: an opaque layered child - it cannot blend with what is under it, it blits
#: every pixel - so a canvas as tall as the taskbar lands its first row on that
#: separator and wipes it out for exactly the width of the bar. Measured: the
#: line breaks between x=29 and x=268 with a 240px bar. Staying two rows inside
#: leaves the shell's own edge untouched.
TASKBAR_EDGE_INSET = 2


@dataclass(frozen=True)
class TaskbarInfo:
    hwnd: int
    left: int
    top: int
    right: int
    bottom: int
    edge: int
    tray_notify_left: int | None
    task_list_right: int | None
    dpi: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def is_horizontal(self) -> bool:
        return self.edge in (ABE_BOTTOM, 1)  # ABE_TOP == 1

    @property
    def scale(self) -> float:
        return self.dpi / 96.0


@dataclass(frozen=True)
class Slot:
    """Where to put the bar, in both screen and parent-relative coordinates."""

    screen_x: int
    screen_y: int
    width: int
    height: int
    child_x: int
    child_y: int


def _find_child(parent: int, cls: str) -> int:
    return user32.FindWindowExW(parent, None, cls, None)


def _find_child_deep(parent: int, cls: str, depth: int = 2) -> int:
    """FindWindowEx only sees direct children; the task list can sit one level in."""
    direct = _find_child(parent, cls)
    if direct:
        return direct
    if depth <= 0:
        return 0
    child = user32.GetWindow(parent, GW_CHILD)
    while child:
        found = _find_child_deep(child, cls, depth - 1)
        if found:
            return found
        child = user32.GetWindow(child, GW_HWNDNEXT)
    return 0


def _taskbar_edge(hwnd: int) -> int:
    data = APPBARDATA()
    data.cbSize = ctypes.sizeof(APPBARDATA)
    data.hWnd = hwnd
    if shell32.SHAppBarMessage(ABM_GETTASKBARPOS, ctypes.byref(data)):
        return int(data.uEdge)
    return ABE_BOTTOM


def find_taskbar() -> TaskbarInfo | None:
    """Locate the primary taskbar and its landmark children."""
    hwnd = user32.FindWindowW(TASKBAR_CLASS, None)
    if not hwnd:
        log.warning("Shell_TrayWnd not found")
        return None
    rect = window_rect(hwnd)
    if rect is None:
        return None

    tray_notify = _find_child(hwnd, TRAY_NOTIFY_CLASS)
    tray_rect = window_rect(tray_notify) if tray_notify else None
    task_list = _find_child_deep(hwnd, TASK_LIST_CLASS)
    list_rect = window_rect(task_list) if task_list else None

    try:
        dpi = int(user32.GetDpiForWindow(hwnd)) or 96
    except Exception:  # noqa: BLE001 - missing before Win10 1607; 96 is the safe default
        dpi = 96

    return TaskbarInfo(
        hwnd=hwnd,
        left=rect[0],
        top=rect[1],
        right=rect[2],
        bottom=rect[3],
        edge=_taskbar_edge(hwnd),
        tray_notify_left=tray_rect[0] if tray_rect else None,
        task_list_right=list_rect[2] if list_rect else None,
        dpi=dpi,
    )


def compute_slot(
    info: TaskbarInfo,
    *,
    bar_width: int,
    bar_height: int,
    margin: int = 12,
) -> Slot | None:
    """Right-align the bar against the notification area, shrinking if crowded.

    Both axes shrink to fit: the width against the app icons, the height against
    `TASKBAR_EDGE_INSET`. The returned size is what the caller must actually
    paint - a frame rendered at the requested size instead would spill over the
    taskbar's own edges on one axis and be clipped on the other.

    Returns None when the taskbar is vertical (left/right edge) - a wide
    horizontal bar has nowhere to go there, so the caller falls back to floating.
    """
    if not info.is_horizontal:
        log.info("taskbar is vertical, skipping embedded mode")
        return None

    anchor_right = info.tray_notify_left if info.tray_notify_left else info.right - 8
    width = bar_width
    x = anchor_right - margin - width

    # Do not slide under the app icons: shrink first, give up only if too narrow.
    floor = (info.task_list_right + 8) if info.task_list_right else info.left + 8
    if x < floor:
        width = max(MIN_BAR_WIDTH, anchor_right - margin - floor)
        x = anchor_right - margin - width
        if width < MIN_BAR_WIDTH or x < info.left:
            log.info("no room on the taskbar (width %d)", width)
            return None

    inset = max(1, round(TASKBAR_EDGE_INSET * info.scale))
    usable = max(1, info.height - inset * 2)
    height = min(bar_height, usable)
    y = info.top + inset + (usable - height) // 2
    return Slot(
        screen_x=x,
        screen_y=y,
        width=width,
        height=height,
        child_x=x - info.left,
        child_y=y - info.top,
    )


def describe() -> str:
    """One-line diagnostic used by --diagnose."""
    info = find_taskbar()
    if info is None:
        return "taskbar not found"
    return (
        f"Shell_TrayWnd hwnd={info.hwnd} rect=({info.left},{info.top},{info.right},"
        f"{info.bottom}) edge={info.edge} dpi={info.dpi} "
        f"trayNotifyLeft={info.tray_notify_left} taskListRight={info.task_list_right}"
    )


def enumerate_children(hwnd: int) -> list[tuple[str, tuple[int, int, int, int] | None]]:
    """Taskbar children front-to-back, for diagnostics."""
    out: list[tuple[str, tuple[int, int, int, int] | None]] = []
    child = user32.GetWindow(hwnd, GW_CHILD)
    while child:
        out.append((window_class(child), window_rect(child)))
        child = user32.GetWindow(child, GW_HWNDNEXT)
    return out
