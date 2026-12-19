"""Click-through detail popup: every window Anthropic reports, the plan, the
connection state, and a manual refresh.

Rows are real widgets rather than one big paintEvent so per-model windows can
appear and disappear as the API starts or stops reporting them.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QFont, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.models import ConnectionState, LimitWindow, UsageSnapshot, humanize_age
from ..i18n import percent as percent_text
from ..i18n import t
from . import bars
from .theme import Palette

WIDTH = 320
RADIUS = 12
PAD = 16

BUTTON_STYLE = """
QPushButton {
    background: rgba(255,255,255,0.08);
    border: 1px solid rgba(255,255,255,0.12);
    border-radius: 6px;
    color: rgba(255,255,255,0.90);
    padding: 6px 12px;
    font-size: 12px;
}
QPushButton:hover  { background: rgba(255,255,255,0.14); }
QPushButton:pressed { background: rgba(255,255,255,0.20); }
"""

FOOTER_STYLE = "color: rgba(255,255,255,0.55); font-size: 11px;"
TITLE_STYLE = "color: rgba(255,255,255,0.95); font-size: 13px; font-weight: 600;"


class LimitRow(QWidget):
    """Label + percent on one line, bar under it, reset time below."""

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._window = LimitWindow("", "", 0.0)
        self._greyed = False
        self._has_data = True
        self.setFixedHeight(46)

    def set_window(self, window: LimitWindow, *, greyed: bool, has_data: bool) -> None:
        self._window = window
        self._greyed = greyed
        self._has_data = has_data
        self.update()

    def set_palette_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:
        pal = self._palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        width = self.width()

        painter.setFont(bars.ui_font(12))
        painter.setPen(pal.panel_text)
        painter.drawText(
            QRectF(0, 0, width, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._window.label,
        )
        painter.setFont(bars.ui_font(15, QFont.Weight.DemiBold))
        painter.drawText(
            QRectF(0, -2, width, 20),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            percent_text(self._window.percent) if self._has_data else "—",
        )

        color = pal.disabled if self._greyed else pal.for_severity(self._window.severity)
        elapsed = self._window.elapsed_fraction() if self._has_data else None
        bars.render_mini_bars(
            painter,
            QRectF(0, 22, width, 7),
            self._window.fraction,
            color,
            pal.track,
            7,
            marker=elapsed,
            marker_color=pal.panel_text,
        )

        painter.setFont(bars.ui_font(10))
        painter.setPen(pal.panel_muted)
        painter.drawText(
            QRectF(0, 32, width, 14),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            t("resets: {when}", when=self._window.reset_text())
            if self._has_data
            else "veri bekleniyor",
        )
        where = self._window.elapsed_text() if self._has_data else None
        if where:
            painter.drawText(
                QRectF(0, 32, width, 14),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                t("now: {where}", where=where),
            )
        painter.end()


class DetailPanel(QWidget):
    refresh_requested = Signal()
    settings_requested = Signal()
    accounts_requested = Signal()

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._rows: list[LimitRow] = []
        self._account: str | None = None

        self.setWindowFlags(
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(WIDTH)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(PAD, PAD, PAD, PAD)
        layout.setSpacing(10)

        self._title = QLabel(t("Claude usage"))
        self._title.setStyleSheet(TITLE_STYLE)
        layout.addWidget(self._title)

        self._rows_layout = QVBoxLayout()
        self._rows_layout.setSpacing(12)
        layout.addLayout(self._rows_layout)

        self._footer = QLabel("")
        self._footer.setStyleSheet(FOOTER_STYLE)
        self._footer.setWordWrap(True)
        layout.addWidget(self._footer)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._refresh = QPushButton(t("Refresh now"))
        self._refresh.setStyleSheet(BUTTON_STYLE)
        self._refresh.clicked.connect(self.refresh_requested.emit)
        self._settings = QPushButton(t("Settings"))
        self._settings.setStyleSheet(BUTTON_STYLE)
        self._settings.clicked.connect(self._on_settings)
        buttons.addWidget(self._refresh)
        buttons.addWidget(self._settings)
        layout.addLayout(buttons)

        # Full width under the pair: the way into every other account's numbers.
        self._accounts = QPushButton(t("All accounts"))
        self._accounts.setStyleSheet(BUTTON_STYLE)
        self._accounts.clicked.connect(self._on_accounts)
        layout.addWidget(self._accounts)

    def _on_settings(self) -> None:
        self.hide()
        self.settings_requested.emit()

    def _on_accounts(self) -> None:
        self.hide()
        self.accounts_requested.emit()

    # -------------------------------------------------------------------- data

    def set_palette_theme(self, palette: Palette) -> None:
        self._palette = palette
        for row in self._rows:
            row.set_palette_theme(palette)
        self.update()

    def retranslate(self) -> None:
        """Re-label the static widgets after a language change."""
        self._title.setText(t("Claude usage"))
        self._refresh.setText(t("Refresh now"))
        self._settings.setText(t("Settings"))
        self._accounts.setText(t("All accounts"))
        self.update()

    def set_snapshot(self, snapshot: UsageSnapshot) -> None:
        windows = [snapshot.five_hour, snapshot.seven_day, *snapshot.extras]
        greyed = snapshot.state in (
            ConnectionState.AUTH_EXPIRED,
            ConnectionState.NO_CREDENTIALS,
        )

        while len(self._rows) < len(windows):
            row = LimitRow(self._palette, self)
            self._rows.append(row)
            self._rows_layout.addWidget(row)
        for index, row in enumerate(self._rows):
            visible = index < len(windows)
            row.setVisible(visible)
            if visible:
                row.set_window(
                    windows[index], greyed=greyed, has_data=snapshot.has_data
                )

        self._footer.setText(self._footer_text(snapshot))
        self.adjustSize()
        self.setFixedWidth(WIDTH)

    def set_account(self, email: str | None) -> None:
        """Which account the numbers belong to, once there is more than one."""
        self._account = email

    def _footer_text(self, snapshot: UsageSnapshot) -> str:
        parts: list[str] = []
        if self._account:
            parts.append(self._account)
        if snapshot.plan:
            parts.append(snapshot.plan)
        if snapshot.state is not ConnectionState.OK:
            parts.append(snapshot.error or snapshot.state.value)
        if snapshot.has_data:
            parts.append(t("updated {age}", age=humanize_age(snapshot.age())))
        return "  ·  ".join(parts)

    # ------------------------------------------------------------------ layout

    def show_for(self, anchor: QRect) -> None:
        self.adjustSize()
        self.setFixedWidth(WIDTH)
        x = anchor.right() - self.width()
        y = anchor.top() - self.height() - 8
        screen = QApplication.screenAt(anchor.center()) or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left() + 4, min(x, area.right() - self.width() - 4))
            if y < area.top() + 4:
                y = anchor.bottom() + 8
        self.move(QPoint(x, y))
        self.show()
        self.raise_()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(
            QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), RADIUS, RADIUS
        )
        painter.fillPath(path, self._palette.panel_bg)
        painter.setPen(self._palette.panel_border)
        painter.drawPath(path)
        painter.end()
