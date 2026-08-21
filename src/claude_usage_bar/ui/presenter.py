"""Turns a snapshot into the picture the canvas shows.

This is the bar's brain without any window attached: it holds the animated
percentages, renders a frame with QPainter and emits it. `ChildCanvas` puts
those frames on screen; keeping the two apart is what lets the same drawing code
serve the embedded (opaque, blitted) and floating (layered, alpha) paths.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QObject,
    QPropertyAnimation,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QImage, QPainter

from ..core.models import ConnectionState, UsageSnapshot
from . import bars
from .theme import STALE_OPACITY, Metrics, Palette

ANIMATION_MS = 250


class BarPresenter(QObject):
    image_ready = Signal(QImage)

    def __init__(
        self,
        metrics: Metrics,
        palette: Palette,
        *,
        show_percent_text: bool = True,
        show_weekly_percent: bool = True,
        background_style: str = "auto",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._metrics = metrics
        self._palette = palette
        self.show_percent_text = show_percent_text
        self.show_weekly_percent = show_weekly_percent
        self.background_style = background_style

        self._snapshot = UsageSnapshot.empty(ConnectionState.OK)
        self._five = 0.0
        self._seven = 0.0
        self._hovered = False
        self._background: QColor | None = None
        self._scale = 1.0

        self._anim_five = self._make_animation(b"fiveValue")
        self._anim_seven = self._make_animation(b"sevenValue")

    def _make_animation(self, prop: bytes) -> QPropertyAnimation:
        animation = QPropertyAnimation(self, prop, self)
        animation.setDuration(ANIMATION_MS)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        return animation

    # ----------------------------------------------------- animated properties

    def _get_five(self) -> float:
        return self._five

    def _set_five(self, value: float) -> None:
        self._five = value
        self.emit_frame()

    def _get_seven(self) -> float:
        return self._seven

    def _set_seven(self, value: float) -> None:
        self._seven = value
        self.emit_frame()

    fiveValue = Property(float, _get_five, _set_five)
    sevenValue = Property(float, _get_seven, _set_seven)

    # -------------------------------------------------------------------- data

    @property
    def snapshot(self) -> UsageSnapshot:
        return self._snapshot

    @property
    def metrics(self) -> Metrics:
        return self._metrics

    def set_snapshot(self, snapshot: UsageSnapshot) -> None:
        self._snapshot = snapshot
        started = self._animate(self._anim_five, self._five, snapshot.five_hour.percent)
        started |= self._animate(self._anim_seven, self._seven, snapshot.seven_day.percent)
        if not started:
            self.emit_frame()  # state or colour may still have changed

    @staticmethod
    def _animate(animation: QPropertyAnimation, start: float, end: float) -> bool:
        if abs(end - start) < 0.05:
            return False
        animation.stop()
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.start()
        return True

    def set_hovered(self, hovered: bool) -> None:
        if hovered != self._hovered:
            self._hovered = hovered
            self.emit_frame()

    def set_background(self, color: QColor | None) -> None:
        """Opaque colour for the embedded canvas, None for layered/alpha."""
        if color != self._background:
            self._background = color
            self.emit_frame()

    def set_scale(self, scale: float) -> None:
        scale = max(0.5, float(scale))
        if abs(scale - self._scale) > 0.001:
            self._scale = scale
            self.emit_frame()

    def set_palette_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.emit_frame()

    def set_metrics(self, metrics: Metrics) -> None:
        self._metrics = metrics
        self.emit_frame()

    def set_flags(
        self,
        *,
        show_percent_text: bool,
        show_weekly_percent: bool,
        background_style: str | None = None,
    ) -> None:
        self.show_percent_text = show_percent_text
        self.show_weekly_percent = show_weekly_percent
        if background_style is not None:
            self.background_style = background_style
        self.emit_frame()

    # ------------------------------------------------------------------ render

    def emit_frame(self) -> None:
        self.image_ready.emit(self.render())

    def render(self) -> QImage:
        metrics = self._metrics
        width = max(1, round(metrics.width * self._scale))
        height = max(1, round(metrics.height * self._scale))

        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        opaque = self._background is not None
        image.fill(self._background if opaque else Qt.GlobalColor.transparent)

        painter = QPainter(image)
        painter.scale(self._scale, self._scale)
        if self._snapshot.state is not ConnectionState.OK:
            painter.setOpacity(STALE_OPACITY if self._snapshot.is_usable else 0.75)

        # Paint the animated values, not the raw snapshot, so the bar glides.
        animated = replace(
            self._snapshot,
            five_hour=replace(self._snapshot.five_hour, percent=self._five),
            seven_day=replace(self._snapshot.seven_day, percent=self._seven),
        )
        bars.render_bar(
            painter,
            metrics,
            self._palette,
            animated,
            hovered=self._hovered,
            show_weekly_percent=self.show_weekly_percent,
            show_percent_text=self.show_percent_text,
            background_style=self.background_style,
        )
        painter.end()
        return image
