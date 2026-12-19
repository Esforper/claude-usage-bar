"""Hover card for the bar.

Qt's built-in tooltip cannot show a bar or control its own padding, and a plain
grey box would undercut the widget it describes - so this is a small painted
window instead.
"""

from __future__ import annotations

from datetime import UTC, datetime

from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtWidgets import QApplication, QWidget

from ..core.models import ConnectionState, LimitWindow, UsageSnapshot, humanize_age
from ..i18n import percent as percent_text
from ..i18n import t
from . import bars
from .theme import Palette

WIDTH = 268
PAD = 14
ROW_LABEL_H = 16
ROW_BAR_H = 6
ROW_RESET_H = 15
ROW_GAP = 14
FOOTER_H = 18
RADIUS = 10

STATE_MESSAGES = {
    ConnectionState.STALE: "no connection - last known values",
    ConnectionState.OFFLINE: "offline - last known values",
    ConnectionState.AUTH_EXPIRED: "oturum tazelenmeyi bekliyor",
    ConnectionState.NO_CREDENTIALS: "sign in with Claude Code",
}


class UsageTooltip(QWidget):
    """Painted hover card. Call `show_for` with the bar's screen rect."""

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._snapshot = UsageSnapshot.empty(ConnectionState.OK)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.ToolTip
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedWidth(WIDTH)

    def set_palette_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    # ------------------------------------------------------------------ layout

    def _rows(self) -> list[LimitWindow]:
        rows = [self._snapshot.five_hour, self._snapshot.seven_day]
        rows.extend(self._snapshot.extras)
        return rows

    def _height(self) -> int:
        row_h = ROW_LABEL_H + 4 + ROW_BAR_H + 4 + ROW_RESET_H
        count = len(self._rows())
        return PAD * 2 + count * row_h + (count - 1) * (ROW_GAP - 8) + 10 + FOOTER_H

    def show_for(self, snapshot: UsageSnapshot, anchor: QRect) -> None:
        """Place the card above `anchor`, nudged to stay on screen."""
        self._snapshot = snapshot
        self.setFixedHeight(self._height())

        x = anchor.right() - self.width()
        y = anchor.top() - self.height() - 8

        screen = QApplication.screenAt(anchor.center()) or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left() + 4, min(x, area.right() - self.width() - 4))
            if y < area.top() + 4:
                y = anchor.bottom() + 8
        self.move(QPoint(x, y))
        self.update()
        self.show()
        self.raise_()

    # ---------------------------------------------------------------- painting

    def paintEvent(self, event) -> None:
        pal = self._palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1),
                            RADIUS, RADIUS)
        painter.fillPath(path, pal.panel_bg)
        painter.setPen(pal.panel_border)
        painter.drawPath(path)

        now = datetime.now(UTC)
        inner = self.width() - PAD * 2
        y = float(PAD)

        for index, window in enumerate(self._rows()):
            color = pal.for_severity(window.severity)
            if self._snapshot.state in (
                ConnectionState.AUTH_EXPIRED,
                ConnectionState.NO_CREDENTIALS,
            ):
                color = pal.disabled

            painter.setFont(bars.ui_font(12))
            painter.setPen(pal.panel_text)
            painter.drawText(
                QRectF(PAD, y, inner, ROW_LABEL_H),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                window.label,
            )
            painter.setFont(bars.ui_font(12, QFont.Weight.DemiBold))
            painter.drawText(
                QRectF(PAD, y, inner, ROW_LABEL_H),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                percent_text(window.percent) if self._snapshot.has_data else "—",
            )
            y += ROW_LABEL_H + 4

            bars.render_mini_bars(
                painter, QRectF(PAD, y, inner, ROW_BAR_H),
                window.fraction, color, pal.track, ROW_BAR_H,
                marker=window.elapsed_fraction() if self._snapshot.has_data else None,
                marker_color=pal.panel_text,
            )
            y += ROW_BAR_H + 4

            painter.setFont(bars.ui_font(10))
            painter.setPen(pal.panel_muted)
            painter.drawText(
                QRectF(PAD, y, inner, ROW_RESET_H),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                t("resets: {when}", when=window.reset_text(now))
                if self._snapshot.has_data
                else t("waiting for data"),
            )
            y += ROW_RESET_H
            if index < len(self._rows()) - 1:
                y += ROW_GAP - 8

        y += 6
        painter.setPen(QColor(255, 255, 255, 22))
        painter.drawLine(int(PAD), int(y), int(self.width() - PAD), int(y))
        y += 6

        painter.setFont(bars.ui_font(10))
        painter.setPen(pal.panel_muted)
        painter.drawText(
            QRectF(PAD, y, inner, FOOTER_H),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._footer(now),
        )
        painter.end()

    def _footer(self, now: datetime) -> str:
        parts: list[str] = []
        if self._snapshot.plan:
            parts.append(self._snapshot.plan)
        message = STATE_MESSAGES.get(self._snapshot.state)
        if message:
            parts.append(message)
        elif self._snapshot.state is ConnectionState.OK:
            parts.append(humanize_age(self._snapshot.age(now)))
        return "  ·  ".join(parts) or "—"
