"""Detects when a fullscreen app or presentation is in front, so the floating
bar can get out of the way. Embedded mode does not need this - the taskbar
hides itself and takes its children with it.
"""

from __future__ import annotations

import ctypes
import logging

from ._win import (
    QUNS_BUSY,
    QUNS_PRESENTATION_MODE,
    QUNS_RUNNING_D3D_FULL_SCREEN,
    shell32,
)

log = logging.getLogger(__name__)

_BUSY_STATES = {QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE}


def fullscreen_active() -> bool:
    """True while a game, video or presentation owns the screen."""
    state = ctypes.c_int(0)
    try:
        result = shell32.SHQueryUserNotificationState(ctypes.byref(state))
    except OSError as exc:
        log.debug("SHQueryUserNotificationState failed: %s", exc)
        return False
    if result != 0:  # non-zero HRESULT
        return False
    return state.value in _BUSY_STATES
