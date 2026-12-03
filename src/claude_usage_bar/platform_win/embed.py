"""Owns the bar's window: where it lives, how it stays there, and what colour
sits behind it.

EMBEDDED  a WS_CHILD of Shell_TrayWnd. Inherits the taskbar's own behaviour -
          auto-hide, fullscreen apps and monitor changes need no code at all,
          because a child window simply moves and hides with its parent.
          It cannot blend with the taskbar's composited background, so the
          background colour is sampled from the taskbar and repainted.
FLOATING  a layered top-most window with real per-pixel alpha, laid over the
          taskbar's free strip (or above it when the taskbar is vertical, full
          or auto-hidden). Used when embedding is impossible (the shell refuses
          a foreign child, vertical taskbar, no room) or when the user asks.

Being seen comes from WS_EX_LAYERED, not from z-order - see `child_canvas`. So
a sibling drawing above us is nudged back down and otherwise ignored; only
losing the taskbar as our parent counts as embedding having failed, and three of
those in a row demote to FLOATING so the bar can never silently vanish.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from enum import StrEnum

from PySide6.QtCore import QObject, QRect, QTimer, Signal
from PySide6.QtGui import QColor

from ._win import GW_CHILD, GW_HWNDNEXT, user32, window_rect
from .child_canvas import ChildCanvas, sample_taskbar_color
from .fullscreen import fullscreen_active
from .taskbar import Slot, TaskbarInfo, compute_slot, find_taskbar

log = logging.getLogger(__name__)

WATCHDOG_MS = 800
COLOR_SAMPLE_EVERY = 12  # watchdog ticks between background re-samples
MAX_REATTACH_FAILURES = 3
FLOATING_GAP = 6
FALLBACK_BACKGROUND = QColor(32, 32, 32)
MIN_PAINTED = 8


class EmbedMode(StrEnum):
    EMBEDDED = "embedded"
    FLOATING = "floating"


class EmbedController(QObject):
    mode_changed = Signal(str)
    background_changed = Signal(object)  # QColor for embedded, None for floating
    scale_changed = Signal(float)
    #: Logical size the window actually ended up with, which is not the size
    #: that was asked for whenever `compute_slot` had to shrink it.
    painted_size_changed = Signal(int, int)

    def __init__(
        self,
        canvas: ChildCanvas,
        *,
        preferred: EmbedMode = EmbedMode.EMBEDDED,
        bar_width: int = 240,
        bar_height: int = 48,
        margin: int = 12,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.preferred = preferred
        self.bar_width = bar_width
        self.bar_height = bar_height
        self.margin = margin

        self.mode: EmbedMode | None = None
        self.scale = 1.0
        self._painted: tuple[int, int] | None = None
        self._taskbar_hwnd = 0
        self._last_slot: Slot | None = None
        self._float_geometry: tuple[int, int, int, int] | None = None
        self._lost_parent = 0
        self._demoted = False
        self._ticks = 0
        self._background: QColor | None = None
        self._hidden_for_fullscreen = False
        self._suspended = False

        self._timer = QTimer(self)
        self._timer.setInterval(WATCHDOG_MS)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------ public

    def start(self) -> None:
        self._suspended = False
        self.apply()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._suspended = True
        self.canvas.set_visible(False)

    def set_preferred(self, mode: EmbedMode) -> None:
        """User picked a mode; clear any earlier automatic demotion."""
        self.preferred = mode
        self._demoted = False
        self._lost_parent = 0
        self.mode = None  # force the window to be rebuilt in the new shape
        self.apply()

    def set_geometry(
        self, *, bar_width: int, bar_height: int, margin: int | None = None
    ) -> None:
        self.bar_width = bar_width
        self.bar_height = bar_height
        if margin is not None:
            self.margin = margin
        self._last_slot = None
        self._painted = None  # re-announce even if the shrunk size is unchanged
        self.apply()

    def rect(self) -> QRect:
        """Screen rect of the bar in logical pixels, for anchoring popups."""
        rect = window_rect(self.canvas.hwnd)
        if rect is None:
            return QRect(0, 0, self.bar_width, self.bar_height)
        left, top, right, bottom = (int(v / self.scale) for v in rect)
        return QRect(left, top, right - left, bottom - top)

    def apply(self) -> None:
        if self._suspended:
            return
        want_embedded = self.preferred is EmbedMode.EMBEDDED and not self._demoted
        if want_embedded and self._attach_embedded():
            return
        self._attach_floating()

    # --------------------------------------------------------------- embedded

    def _slot_for(self, info: TaskbarInfo) -> Slot | None:
        """Config sizes are logical pixels; taskbar coordinates are physical."""
        scale = info.scale
        slot = compute_slot(
            info,
            bar_width=round(self.bar_width * scale),
            bar_height=round(self.bar_height * scale),
            margin=round(self.margin * scale),
        )
        if slot is None:
            return None

        # `compute_slot` shrinks on both axes to fit. Whatever survived is the
        # size the frame has to be drawn at: the canvas is opaque, so a window
        # row or column we never paint shows as a black strip rather than as
        # nothing. Snapping to whole logical pixels first keeps the painted
        # frame and the window exactly the same size at fractional DPI scales.
        width = max(MIN_PAINTED, int(slot.width / scale))
        height = max(MIN_PAINTED, int(slot.height / scale))
        self._set_painted(width, height)
        return replace(
            slot,
            width=round(width * scale),
            height=round(height * scale),
        )

    def _attach_embedded(self) -> bool:
        info = find_taskbar()
        if info is None:
            return False
        slot = self._slot_for(info)
        if slot is None:
            return False

        self._set_scale(info.scale)
        rebuilt = self.mode is not EmbedMode.EMBEDDED or not self.canvas.hwnd
        if rebuilt:
            try:
                self.canvas.create(
                    info.hwnd, slot.child_x, slot.child_y, slot.width, slot.height
                )
            except OSError as exc:
                # Typically ERROR_ACCESS_DENIED (5): this shell refuses foreign
                # children outright, and retrying will not change its mind.
                # Without demoting here the floating watchdog would retry every
                # tick, rebuilding the window and flipping its size each time.
                log.warning(
                    "could not create the embedded window, staying floating: %s", exc
                )
                self._demoted = True
                return False
            self._last_slot = slot

        self._taskbar_hwnd = info.hwnd
        self._sample_background(info, slot)
        self._place(slot)
        self._set_mode(EmbedMode.EMBEDDED)
        return True

    def _place(self, slot: Slot) -> None:
        if self._last_slot == slot and self.canvas.is_visible():
            return
        self._last_slot = slot
        self.canvas.set_geometry(slot.child_x, slot.child_y, slot.width, slot.height)

    def _sample_background(self, info: TaskbarInfo, slot: Slot) -> None:
        """Match the taskbar's own colour, including any tint the user has set."""
        floor = (info.task_list_right + 10) if info.task_list_right else info.left + 10
        x = slot.screen_x - 20
        if x <= floor:
            x = max(info.left + 4, slot.screen_x - 6)
        y = info.top + info.height // 2
        rgb = sample_taskbar_color(x, y)
        color = QColor(*rgb) if rgb else FALLBACK_BACKGROUND
        if color != self._background:
            self._background = color
            self.background_changed.emit(color)

    # --------------------------------------------------------------- floating

    def _attach_floating(self) -> None:
        info = find_taskbar()
        if info is not None:
            self._set_scale(info.scale)
        x, y, width, height = self._floating_geometry(info)

        if self.mode is not EmbedMode.FLOATING or not self.canvas.hwnd:
            try:
                self.canvas.create(None, x, y, width, height)
            except OSError as exc:
                log.error("could not create the floating window: %s", exc)
                return
            if self._background is not None:
                self._background = None
                self.background_changed.emit(None)  # layered: real alpha

        self.canvas.set_geometry(x, y, width, height)
        self._float_geometry = (x, y, width, height)
        self._taskbar_hwnd = info.hwnd if info else 0
        self._last_slot = None
        self._set_mode(EmbedMode.FLOATING)

    def _floating_geometry(self, info: TaskbarInfo | None) -> tuple[int, int, int, int]:
        # On a visible horizontal taskbar, sit inside it in the same slot the
        # embedded mode would use; the window is top-most and re-raised by the
        # watchdog, so it stays drawn over the taskbar's free strip.
        if info is not None and info.is_horizontal and self._taskbar_on_screen(info):
            slot = self._slot_for(info)  # also announces the shrunk painted size
            if slot is not None:
                return slot.screen_x, slot.screen_y, slot.width, slot.height

        # Otherwise nothing constrains the window, so it gets the size it asked for.
        self._set_painted(self.bar_width, self.bar_height)
        width = round(self.bar_width * self.scale)
        height = round(self.bar_height * self.scale)
        margin = round(self.margin * self.scale)

        if info is not None and info.is_horizontal:
            anchor_right = info.tray_notify_left or info.right
            x = anchor_right - margin - width
            y = info.top - height - FLOATING_GAP
            if y < 0:  # taskbar sits at the top edge
                y = info.bottom + FLOATING_GAP
            return x, y, width, height

        screen_w = user32.GetSystemMetrics(0)
        screen_h = user32.GetSystemMetrics(1)
        return screen_w - width - margin, screen_h - height - margin - 60, width, height

    @staticmethod
    def _taskbar_on_screen(info: TaskbarInfo) -> bool:
        """False while an auto-hidden taskbar is tucked away below the screen."""
        screen_h = user32.GetSystemMetrics(1)  # primary monitor, physical pixels
        return info.top >= 0 and info.bottom <= screen_h + 1 and info.height > 8

    # ---------------------------------------------------------------- watchdog

    def _tick(self) -> None:
        if self._suspended or not self.canvas.hwnd:
            return
        self._ticks += 1
        if self.mode is EmbedMode.EMBEDDED:
            self._tick_embedded()
        else:
            self._tick_floating()

    def _tick_embedded(self) -> None:
        # explorer.exe restarting invalidates the parent handle; rebuild.
        if not self._taskbar_hwnd or not user32.IsWindow(self._taskbar_hwnd):
            log.info("taskbar handle is invalid (explorer may have restarted)")
            self.mode = None
            self._last_slot = None
            self.apply()
            return

        info = find_taskbar()
        if info is None or info.hwnd != self._taskbar_hwnd:
            self.mode = None
            self._last_slot = None
            self.apply()
            return

        slot = self._slot_for(info)
        if slot is None:
            log.info("no room left on the taskbar, switching to floating")
            self.mode = None
            self._attach_floating()
            return

        self._place(slot)
        if self._ticks % COLOR_SAMPLE_EVERY == 0:
            self._sample_background(info, slot)

        index = self._zorder_index()
        if index == 0:
            self._lost_parent = 0
            return

        if index > 0:
            # Another taskbar child sits above us in sibling order. That is not
            # a visibility problem - being seen comes from WS_EX_LAYERED, not
            # from z-order - so nudge back to the top and carry on. Demoting on
            # this would drop the bar out of the taskbar over nothing.
            self.canvas.raise_to_top()
            self._lost_parent = 0
            return

        # index < 0: we are no longer a child of the taskbar at all. That is a
        # real failure - rebuild, and give up on embedding if it keeps happening.
        self._lost_parent += 1
        log.info("window is not a child of the taskbar (%d)", self._lost_parent)
        if self._lost_parent >= MAX_REATTACH_FAILURES:
            log.warning("embedding failed %d times, demoting to floating", self._lost_parent)
            self._demoted = True
        self.mode = None
        self.apply()

    def _tick_floating(self) -> None:
        # A floating window has to dodge fullscreen apps itself; an embedded one
        # gets that for free from the taskbar.
        busy = fullscreen_active()
        if busy != self._hidden_for_fullscreen:
            self._hidden_for_fullscreen = busy
            self.canvas.set_visible(not busy)
        if busy:
            return

        info = find_taskbar()
        geometry = self._floating_geometry(info)
        if geometry != self._float_geometry:
            self._float_geometry = geometry
            self.canvas.set_geometry(*geometry)
        else:
            # Clicking the taskbar brings it above us; take the top back without
            # re-blitting an unchanged frame every tick.
            self.canvas.raise_to_top()

        # Recover automatically if embedding became possible again.
        if self.preferred is EmbedMode.EMBEDDED and not self._demoted:
            self.apply()

    def _zorder_index(self) -> int:
        """Our position among taskbar children, front to back. 0 == topmost."""
        target = self.canvas.hwnd
        child = user32.GetWindow(self._taskbar_hwnd, GW_CHILD)
        index = 0
        while child:
            if child == target:
                return index
            index += 1
            child = user32.GetWindow(child, GW_HWNDNEXT)
        return -1

    # ------------------------------------------------------------------ state

    def _set_mode(self, mode: EmbedMode) -> None:
        if mode != self.mode:
            self.mode = mode
            log.info("placement mode: %s", mode.value)
            self.mode_changed.emit(mode.value)

    def _set_scale(self, scale: float) -> None:
        if abs(scale - self.scale) > 0.001:
            self.scale = scale
            self.scale_changed.emit(scale)

    def _set_painted(self, width: int, height: int) -> None:
        if (width, height) != self._painted:
            self._painted = (width, height)
            log.info("painted size: %dx%d (logical)", width, height)
            self.painted_size_changed.emit(width, height)
