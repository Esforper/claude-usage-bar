r"""Wires everything together.

Data flows one way:

    poller -> UsageSnapshot -> presenter -> QImage -> canvas (the taskbar window)
                            \-> tray icon, tooltip, detail panel, notifier

Nothing downstream calls back into the poller except through explicit user
actions, which keeps the update path easy to follow.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QFileSystemWatcher, QObject, QPoint, QRect, QTimer
from PySide6.QtWidgets import QApplication

from .config import Config, state_dir
from .core.credentials import CredentialStore
from .core.models import ConnectionState, UsageSnapshot
from .core.poller import UsagePoller
from .i18n import set_language
from .platform_win import autostart, credential_manager
from .platform_win._win import set_dpi_awareness
from .platform_win.child_canvas import ChildCanvas
from .platform_win.embed import EmbedController, EmbedMode
from .platform_win.processes import is_claude_code_running
from .platform_win.singleton import SingleInstance
from .ui import theme
from .ui.detail_panel import DetailPanel
from .ui.notifier import ThresholdNotifier
from .ui.presenter import BarPresenter
from .ui.settings_dialog import SettingsDialog
from .ui.theme import Metrics
from .ui.tooltip import UsageTooltip
from .ui.tray import TrayIcon

log = logging.getLogger(__name__)

HOVER_DELAY_MS = 400
CLOCK_TICK_MS = 1000


class ClaudeUsageBarApp(QObject):
    def __init__(self, argv: list[str]) -> None:
        super().__init__()
        set_dpi_awareness()  # must happen before QApplication reads the DPI

        self.qt = QApplication(argv)
        self.qt.setQuitOnLastWindowClosed(False)
        self.qt.setApplicationName("Claude Usage Bar")
        self.qt.setApplicationDisplayName("Claude Usage Bar")

        self.state_dir = state_dir()
        self.config = Config.load()
        # Before any widget is built: every label is translated at construction.
        set_language(self.config.language)
        self.palette = theme.palette(self.config.theme)

        self.store = CredentialStore(
            state_dir=self.state_dir,
            fallback_loaders=[credential_manager.load],
            is_peer_active=is_claude_code_running,
            read_only=self.config.read_only_credentials,
        )
        self.poller = UsagePoller(
            self.store, interval_seconds=self.config.poll_interval_sec, parent=self
        )

        self._build_ui()
        self._connect()
        self._watch_credentials()

        self._clock = QTimer(self)
        self._clock.setInterval(CLOCK_TICK_MS)
        self._clock.timeout.connect(self._tick_clock)

    # -------------------------------------------------------------------- setup

    def _build_ui(self) -> None:
        self.presenter = BarPresenter(
            Metrics(width=self.config.bar_width, height=self.config.bar_height),
            self.palette,
            show_percent_text=self.config.show_percent_text,
            show_weekly_percent=self.config.show_weekly_percent,
            background_style=self.config.background_style,
            parent=self,
        )
        self.canvas = ChildCanvas(parent=self)
        self.embed = EmbedController(
            self.canvas,
            preferred=EmbedMode(self.config.embed_mode),
            bar_width=self.config.bar_width,
            bar_height=self.config.bar_height,
            margin=self.config.margin,
            parent=self,
        )

        self.tooltip = UsageTooltip(self.palette)
        self.panel = DetailPanel(self.palette)

        self.tray = TrayIcon(
            self.palette,
            embed_mode=self.config.embed_mode,
            bar_width=self.config.bar_width,
            autostart=autostart.is_enabled(),
            parent=self,
        )
        self.notifier = ThresholdNotifier(
            self.tray.notify,
            thresholds=self.config.notify_thresholds,
            enabled=self.config.notify_enabled,
            parent=self,
        )

        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(HOVER_DELAY_MS)
        self._hover_timer.timeout.connect(self._show_tooltip)

    def _connect(self) -> None:
        self.poller.snapshot_ready.connect(self._on_snapshot)

        self.presenter.image_ready.connect(self.canvas.set_image)
        self.embed.background_changed.connect(self.presenter.set_background)
        self.embed.scale_changed.connect(self.presenter.set_scale)
        # The taskbar has the last word on how big the bar gets. Drawing at the
        # configured size instead would clip the percentages on a crowded
        # taskbar and leave an unpainted strip at the bottom on a short one.
        self.embed.painted_size_changed.connect(self._on_painted_size)
        # A rebuilt window starts blank, so hand it a frame straight away.
        self.embed.mode_changed.connect(lambda _mode: self.presenter.emit_frame())
        self.embed.mode_changed.connect(self.tray.set_mode)

        self.canvas.entered.connect(lambda: self._on_hover(True))
        self.canvas.left.connect(lambda: self._on_hover(False))
        self.canvas.clicked.connect(self._on_bar_clicked)
        self.canvas.right_clicked.connect(self._show_menu)

        self.panel.refresh_requested.connect(self.poller.refresh_now)
        self.panel.settings_requested.connect(self._open_settings)

        self.tray.refresh_requested.connect(self.poller.refresh_now)
        self.tray.toggle_bar_requested.connect(self._toggle_bar)
        self.tray.settings_requested.connect(self._open_settings)
        self.tray.quit_requested.connect(self.quit)
        self.tray.mode_selected.connect(self._on_mode_selected)
        self.tray.width_selected.connect(self._on_width_selected)
        self.tray.autostart_toggled.connect(autostart.set_enabled)
        self.tray.activated.connect(self._on_bar_clicked)

    def _watch_credentials(self) -> None:
        """Pick up a token Claude Code renews the moment it hits the disk."""
        self._watcher = QFileSystemWatcher(self)
        path = self.store.resolved_path()
        if path is not None:
            self._watcher.addPath(str(path))
        self._watcher.fileChanged.connect(self._on_credentials_changed)

    def _on_credentials_changed(self, path: str) -> None:
        # os.replace drops the watch on Windows, so re-arm it every time.
        if path not in self._watcher.files():
            self._watcher.addPath(path)
        snapshot = self.poller.last_snapshot
        if snapshot is None or snapshot.state is not ConnectionState.OK:
            log.info("credentials file changed, refreshing now")
            self.poller.refresh_now()

    # ----------------------------------------------------------------- runtime

    def run(self) -> int:
        self.tray.show()
        self.tray.set_bar_hidden(self.config.hidden)
        if not self.config.hidden:
            self.embed.start()
        self.poller.set_idle(self.config.hidden)
        self.poller.start()
        self._clock.start()
        return self.qt.exec()

    def quit(self) -> None:
        log.info("shutting down")
        self._clock.stop()
        self.poller.stop()
        self.embed.stop()
        self.canvas.destroy()
        self.tooltip.hide()
        self.panel.hide()
        self.tray.hide()
        self.config.save()
        self.qt.quit()

    # ----------------------------------------------------------------- signals

    def _on_snapshot(self, snapshot: UsageSnapshot) -> None:
        log.debug(
            "snapshot %s 5h=%.1f 7d=%.1f%s",
            snapshot.state.value,
            snapshot.five_hour.percent,
            snapshot.seven_day.percent,
            f" ({snapshot.error})" if snapshot.error else "",
        )
        self.presenter.set_snapshot(snapshot)
        self.tray.update_snapshot(snapshot)
        self.notifier.check(snapshot)
        if self.panel.isVisible():
            self.panel.set_snapshot(snapshot)
        if self.tooltip.isVisible():
            self.tooltip.show_for(snapshot, self._bar_rect())

    def _tick_clock(self) -> None:
        """Keep the relative times ('2h 14m', '12s ago') honest."""
        if self.tooltip.isVisible():
            self.tooltip.update()
        if self.panel.isVisible() and self.poller.last_snapshot is not None:
            self.panel.set_snapshot(self.poller.last_snapshot)

    def _on_hover(self, hovered: bool) -> None:
        self.presenter.set_hovered(hovered)
        if hovered and not self.panel.isVisible():
            self._hover_timer.start()
        else:
            self._hover_timer.stop()
            self.tooltip.hide()

    def _show_tooltip(self) -> None:
        snapshot = self.poller.last_snapshot or self.presenter.snapshot
        self.tooltip.show_for(snapshot, self._bar_rect())

    def _on_bar_clicked(self) -> None:
        self.tooltip.hide()
        self._hover_timer.stop()
        if self.panel.isVisible():
            self.panel.hide()
            return
        snapshot = self.poller.last_snapshot or self.presenter.snapshot
        self.panel.set_snapshot(snapshot)
        self.panel.show_for(self._bar_rect())

    def _show_menu(self, position: QPoint) -> None:
        self.tooltip.hide()
        self._hover_timer.stop()
        self.tray.menu.popup(position)

    def _bar_rect(self) -> QRect:
        if self.config.hidden or not self.canvas.hwnd:
            # Bar is in the tray: anchor popups to the tray corner instead.
            screen = self.qt.primaryScreen()
            area = screen.availableGeometry() if screen else QRect(0, 0, 1280, 720)
            return QRect(area.right() - 220, area.bottom(), 200, 1)
        return self.embed.rect()

    # ---------------------------------------------------------------- commands

    def _toggle_bar(self) -> None:
        self.config.hidden = not self.config.hidden
        self.tray.set_bar_hidden(self.config.hidden)
        if self.config.hidden:
            self.tooltip.hide()
            self.panel.hide()
            self.embed.stop()
            self.canvas.destroy()
        else:
            self.embed.start()
            self.presenter.emit_frame()
        # A hidden bar only feeds the tray icon, so poll far less often.
        self.poller.set_idle(self.config.hidden)
        self.config.save()

    def _on_painted_size(self, width: int, height: int) -> None:
        metrics = self.presenter.metrics
        if (metrics.width, metrics.height) == (width, height):
            return
        self.presenter.set_metrics(Metrics(width=width, height=height))

    def _on_mode_selected(self, mode: str) -> None:
        self.config.embed_mode = mode
        self.config.save()
        if not self.config.hidden:
            self.embed.set_preferred(EmbedMode(mode))

    def _on_width_selected(self, width: int) -> None:
        self.config.bar_width = width
        self.config.save()
        self.tray.set_width(width)
        self._apply_geometry()

    def _apply_geometry(self) -> None:
        self.presenter.set_metrics(
            Metrics(width=self.config.bar_width, height=self.config.bar_height)
        )
        if not self.config.hidden:
            self.embed.set_geometry(
                bar_width=self.config.bar_width,
                bar_height=self.config.bar_height,
                margin=self.config.margin,
            )
            self.presenter.emit_frame()

    def _open_settings(self) -> None:
        self.tooltip.hide()
        self.panel.hide()
        dialog = SettingsDialog(self.config, autostart=autostart.is_enabled())
        dialog.settings_applied.connect(self._apply_settings)
        dialog.autostart_changed.connect(autostart.set_enabled)
        dialog.exec()

    def _apply_settings(self, config: Config) -> None:
        language_changed = config.language != self.config.language
        config.hidden = self.config.hidden
        self.config = config
        self.config.save()

        if language_changed:
            set_language(config.language)
            self._retranslate()

        self.palette = theme.palette(config.theme)
        self.presenter.set_palette_theme(self.palette)
        self.presenter.set_flags(
            show_percent_text=config.show_percent_text,
            show_weekly_percent=config.show_weekly_percent,
            background_style=config.background_style,
        )
        self.tooltip.set_palette_theme(self.palette)
        self.panel.set_palette_theme(self.palette)
        self.tray.set_palette_theme(self.palette)

        self.store.read_only = config.read_only_credentials
        self.poller.set_interval(config.poll_interval_sec)
        self.notifier.configure(
            thresholds=config.notify_thresholds, enabled=config.notify_enabled
        )

        if not config.hidden:
            self.embed.set_preferred(EmbedMode(config.embed_mode))
        self.tray.set_mode(config.embed_mode)
        self.tray.set_width(config.bar_width)
        self._apply_geometry()
        self.poller.refresh_now()

    def _retranslate(self) -> None:
        """Rebuild everything holding text that was translated when it was made.

        The tooltip and the bar itself repaint from scratch on every frame, so
        they need nothing here; the tray menu and the detail panel hold QWidgets
        whose text was set once. A fresh poll re-labels the limit windows, whose
        names come off the parsed response.
        """
        self.tray.retranslate()
        self.panel.retranslate()
        self.tooltip.hide()


def main(argv: list[str] | None = None) -> int:
    argv = list(argv if argv is not None else sys.argv)

    guard = SingleInstance()
    if not guard.acquire():
        log.warning("already running, second instance exiting")
        return 0

    app = ClaudeUsageBarApp(argv)
    try:
        return app.run()
    finally:
        guard.release()
