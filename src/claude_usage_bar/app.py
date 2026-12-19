r"""Wires everything together.

Data flows one way:

    poller -> UsageSnapshot -> presenter -> QImage -> canvas (the taskbar window)
                            \-> tray icon, tooltip, detail panel, notifier

Nothing downstream calls back into the poller except through explicit user
actions, which keeps the update path easy to follow.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QPoint, QRect, QTimer, Signal
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from .config import Config, state_dir
from .core import signin
from .core.accounts import AccountStore
from .core.credentials import CredentialsError, CredentialStore
from .core.models import ConnectionState, UsageSnapshot
from .core.poller import UsagePoller
from .i18n import set_language, t
from .platform_win import autostart, credential_manager, desktop_app, desktop_swap, hotkey
from .platform_win._win import set_dpi_awareness
from .platform_win.child_canvas import ChildCanvas
from .platform_win.embed import EmbedController, EmbedMode
from .platform_win.processes import (
    close_terminal_sessions,
    is_claude_code_running,
    terminal_session_pids,
)
from .platform_win.singleton import SingleInstance
from .ui import theme
from .ui.accounts_dialog import AccountsDialog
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
SWITCH_CHECK_MS = 5000


class ClaudeUsageBarApp(QObject):
    #: From worker threads: the desktop account was read, or a switch ended.
    desktop_state = Signal(str)  # account id the desktop app is on, "" if unknown
    desktop_switched = Signal(str, str)  # account id, error ("" on success)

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
        self.accounts = AccountStore(self.state_dir / "accounts", self.store)
        # Up front, so the first poll already knows which saved copy is only a
        # mirror of Claude Code's session and must not be renewed directly.
        try:
            self.accounts.sync_active()
        except Exception:
            log.exception("could not read the saved accounts")
        self._known_active = self.accounts.active_id
        self._pending_switch: str | None = None
        self._accounts_dialog: AccountsDialog | None = None
        self._sign_in: subprocess.Popen | None = None
        self._desktop_id = ""
        self._desktop_busy = False

        self.poller = UsagePoller(
            self.accounts.store_for(self.config.display_account),
            interval_seconds=self.config.poll_interval_sec,
            before_poll=self.accounts.sync_active,
            parent=self,
        )

        self._build_ui()
        self._connect()
        # Ctrl+Alt+F8: switch Claude Desktop to the next saved account.
        self._desktop_hotkey = hotkey.GlobalHotkey(
            hotkey.MOD_CONTROL | hotkey.MOD_ALT, hotkey.VK_F8, parent=self
        )
        self._desktop_hotkey.pressed.connect(self._cycle_desktop)
        self._hotkey_retry = QTimer(self)
        self._hotkey_retry.setInterval(60_000)
        self._hotkey_retry.timeout.connect(
            lambda: self._desktop_hotkey.try_register() and self._hotkey_retry.stop()
        )
        if not self._desktop_hotkey.registered:
            self._hotkey_retry.start()
        self._watch_credentials()

        self._clock = QTimer(self)
        self._clock.setInterval(CLOCK_TICK_MS)
        self._clock.timeout.connect(self._tick_clock)

        self._switch_timer = QTimer(self)
        self._switch_timer.setInterval(SWITCH_CHECK_MS)
        self._switch_timer.timeout.connect(self._check_pending_switch)
        self._update_account_ui()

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
        self.panel.accounts_requested.connect(self._open_accounts)

        self.tray.refresh_requested.connect(self.poller.refresh_now)
        self.tray.toggle_bar_requested.connect(self._toggle_bar)
        self.tray.settings_requested.connect(self._open_settings)
        self.tray.quit_requested.connect(self.quit)
        self.tray.mode_selected.connect(self._on_mode_selected)
        self.tray.width_selected.connect(self._on_width_selected)
        self.tray.autostart_toggled.connect(autostart.set_enabled)
        self.tray.account_selected.connect(self._show_account)
        self.tray.accounts_requested.connect(self._open_accounts)
        self.tray.desktop_requested.connect(self._switch_desktop)
        self.desktop_state.connect(self._on_desktop_state)
        self.desktop_switched.connect(self._on_desktop_switched)
        self.tray.add_account_requested.connect(self._add_account)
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
        # Save Claude Code's newest tokens straight away. A refresh token works
        # once: if Claude Code renews it and a `/login` then replaces the file
        # before the next poll, the saved copy would hold a dead one.
        threading.Thread(target=self._sync_quietly, daemon=True).start()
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
        self._seed_from_cache()
        self.poller.start()
        self._clock.start()
        # Finding an MSIX install asks PowerShell, which takes a second: do it
        # off the UI thread. It also undoes a desktop switch a crash cut short.
        threading.Thread(target=self._load_desktop_state, daemon=True).start()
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
        self._desktop_hotkey.unregister()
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
        if self.accounts.active_id != self._known_active:
            # A `claude /login` landed: the mirror/owner roles moved with it.
            log.info("Claude Code account changed")
            self._known_active = self.accounts.active_id
            self._set_display_store()
        displayed = self._displayed_id()
        if displayed and snapshot.state is ConnectionState.OK:
            self.accounts.save_usage(displayed, snapshot)
        if self._accounts_dialog is not None and displayed:
            self._accounts_dialog.set_usage(displayed, snapshot)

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

    # ---------------------------------------------------------------- accounts

    def _displayed_id(self) -> str | None:
        """The account on the bar: the pinned one, else Claude Code's own."""
        return self.config.display_account or self.accounts.active_id

    def _update_account_ui(self) -> None:
        accounts = self.accounts.list()
        self.tray.set_accounts(
            [(a.id, a.email) for a in accounts], self.config.display_account, self._desktop_id
        )
        shown = next((a for a in accounts if a.id == self._displayed_id()), None)
        self.panel.set_account(shown.email if shown else None)
        if self._accounts_dialog is not None:
            pending = self.accounts.get(self._pending_switch) if self._pending_switch else None
            self._accounts_dialog.set_accounts(
                accounts,
                active_id=self.accounts.active_id,
                display_id=self._displayed_id(),
                pending_email=pending.email if pending else None,
                desktop_id=self._desktop_id or None,
            )

    def _seed_from_cache(self) -> None:
        displayed = self._displayed_id()
        if displayed:
            self.poller.seed(self.accounts.load_usage(displayed))

    def _set_display_store(self) -> None:
        """Point the poller at the shown account, starting from its last reading."""
        self.poller.set_store(self.accounts.store_for(self.config.display_account))
        self._seed_from_cache()
        self._update_account_ui()

    def _show_account(self, account_id: str) -> None:
        self.config.display_account = account_id
        self.config.save()
        self._set_display_store()

    def _open_accounts(self) -> None:
        self.tooltip.hide()
        self.panel.hide()
        dialog = self._accounts_dialog
        if dialog is None:
            dialog = AccountsDialog(self.accounts.store_for, palette=self.palette)
            dialog.usage_fetched.connect(self.accounts.save_usage)
            dialog.show_on_bar_requested.connect(self._show_account)
            dialog.make_active_requested.connect(self._on_make_active)
            dialog.open_desktop_requested.connect(self._switch_desktop)
            dialog.add_account_requested.connect(self._add_account)
            dialog.remove_requested.connect(self._on_remove_account)
            dialog.cancel_pending_requested.connect(self._cancel_pending_switch)
            self._accounts_dialog = dialog
        self._update_account_ui()
        # Saved readings first, so no row sits on "loading…" while it fetches.
        for account in self.accounts.list():
            if account.id not in dialog.usage:
                cached = self.accounts.load_usage(account.id)
                if cached is not None:
                    dialog.set_usage(account.id, cached)
        snapshot = self.poller.last_snapshot
        displayed = self._displayed_id()
        if snapshot is not None and displayed:
            dialog.set_usage(displayed, snapshot)
        dialog.refresh_usage()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_make_active(self, account_id: str) -> None:
        sessions = terminal_session_pids()
        if not sessions:
            self._switch_account(account_id)
            return

        box = QMessageBox(self._accounts_dialog)
        box.setWindowTitle(t("Switching account"))
        box.setText(
            t(
                "{n} Claude Code session(s) are open in a terminal. They move to the new\n"
                "account on their next message, and Claude Code may pause them with\n"
                "\"This session belongs to another account\" until you answer.",
                n=len(sessions),
            )
        )
        now = box.addButton(t("Switch now"), QMessageBox.ButtonRole.AcceptRole)
        roles = QMessageBox.ButtonRole
        close = box.addButton(t("Close sessions and switch"), roles.DestructiveRole)
        wait = box.addButton(t("Switch when they end"), roles.ActionRole)
        box.addButton(t("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked is now:
            self._switch_account(account_id)
        elif clicked is close:
            close_terminal_sessions()
            self._switch_account(account_id)
        elif clicked is wait:
            self._pending_switch = account_id
            self._switch_timer.start()
            self._update_account_ui()

    def _check_pending_switch(self) -> None:
        if self._pending_switch is None:
            self._switch_timer.stop()
            return
        if not terminal_session_pids():
            account_id, self._pending_switch = self._pending_switch, None
            self._switch_timer.stop()
            self._switch_account(account_id)

    def _cancel_pending_switch(self) -> None:
        self._pending_switch = None
        self._switch_timer.stop()
        self._update_account_ui()

    def _switch_account(self, account_id: str) -> None:
        account = self.accounts.get(account_id)
        try:
            self.accounts.make_active(account_id)
        except CredentialsError as exc:
            log.warning("account switch failed: %s", exc)
            message = t("Could not switch account: {error}", error=exc)
            self.tray.notify("Claude Usage Bar", message)
            self._update_account_ui()
            return
        self._known_active = self.accounts.active_id
        self._set_display_store()
        if account is not None:
            message = t("Claude Code is now signed in as {email}.", email=account.email)
            self.tray.notify("Claude Usage Bar", message)

    def _sync_quietly(self) -> None:
        try:
            self.accounts.sync_active()
        except Exception:  # a background mirror must not crash
            log.exception("could not mirror the active account")

    def _add_account(self) -> None:
        """Sign in to another account in its own console (see `core/signin.py`)."""
        if self._sign_in is not None:
            self.tray.notify("Claude Usage Bar", t("A sign-in is already open."))
            return
        try:
            self._sign_in = signin.start(self.state_dir)
        except CredentialsError as exc:
            log.warning("could not start the sign-in: %s", exc)
            message = t("Could not add the account: {error}", error=exc)
            self.tray.notify("Claude Usage Bar", message)
            return
        self.tray.notify(
            "Claude Usage Bar",
            t(
                "A Claude Code sign-in window opened. Open its link in a private browser\n"
                "window, sign in with the account to add, and paste the code back."
            ),
        )
        self._sign_in_timer = QTimer(self)
        self._sign_in_timer.setInterval(1000)
        self._sign_in_timer.timeout.connect(self._check_sign_in)
        self._sign_in_timer.start()

    def _check_sign_in(self) -> None:
        if self._sign_in is None or self._sign_in.poll() is None:
            return
        self._sign_in_timer.stop()
        self._sign_in = None
        scratch = signin.scratch_dir(self.state_dir)
        try:
            result = signin.read_result(scratch)
            account, saved = self.accounts.add_sign_in(result.oauth, result.account)
        except CredentialsError as exc:
            log.warning("sign-in not added: %s", exc)
            message = t("Could not add the account: {error}", error=exc)
        else:
            if saved:
                message = t("Added {email}.", email=account.email)
            else:
                message = t("{email} is already the active account.", email=account.email)
        finally:
            signin.remove_scratch(scratch)  # never logged out: that would revoke it
        self.tray.notify("Claude Usage Bar", message)
        self._update_account_ui()
        if self._accounts_dialog is not None and self._accounts_dialog.isVisible():
            self._accounts_dialog.refresh_usage()

    # ----------------------------------------------------- Claude Desktop

    def _desktop_install(self) -> tuple[desktop_app.Install, Path]:
        install = desktop_app.find_install()
        if install is None:
            raise desktop_app.DesktopAppError("the Claude desktop app is not installed")
        data_dir = install.data_dir()
        if data_dir is None:
            raise desktop_app.DesktopAppError("the desktop app's data folder was not found")
        return install, data_dir

    def _load_desktop_state(self) -> None:
        """Worker thread: which account the desktop app is on."""
        try:
            _install, data_dir = self._desktop_install()
            if desktop_swap.recover(self.state_dir) and desktop_app.app_pids(data_dir):
                log.error("an unfinished desktop switch was undone while Claude was running")
            self.desktop_state.emit(desktop_swap.current_account(data_dir) or "")
        except Exception:  # a background read must not crash the bar
            log.exception("could not read the desktop app's account")

    def _on_desktop_state(self, account_id: str) -> None:
        self._desktop_id = account_id
        self._update_account_ui()

    def _switch_desktop(self, account_id: str) -> None:
        """Close Claude Desktop, swap its data to `account_id`, open it again."""
        if self._desktop_busy:
            return
        target = self.accounts.get(account_id)
        if target is None:
            return
        try:
            install, data_dir = self._desktop_install()
        except desktop_app.DesktopAppError as exc:
            self.tray.notify(
                "Claude Usage Bar", t("Could not switch Claude Desktop: {error}", error=exc)
            )
            return

        current = desktop_swap.current_account(data_dir)
        if current is None:
            current = self._ask_desktop_account(data_dir)
            if current is None:
                return
        if current == account_id:
            desktop_app.start(install)  # already there: just bring it up
            return

        # Like blackrowan's switcher: ask only when something would be lost or
        # the account needs a first sign-in; otherwise just switch.
        parent = self._accounts_dialog if self._accounts_dialog else None
        lines = [t("Claude Desktop will close and open again as this account.")]
        sessions = desktop_app.code_session_pids(data_dir)
        first_time = account_id not in desktop_swap.parked_accounts(self.state_dir)
        if sessions:
            text = "{n} Claude Code session(s) running in Claude Desktop will stop."
            lines.append(t(text, n=len(sessions)))
        if first_time:
            lines.append(
                t(
                    "First time for this account: Claude opens signed out. "
                    "Sign in once with {email}.",
                    email=target.email,
                )
            )
        lines.append(
            t("Never use Log out inside Claude: it ends that account's saved sign-in.")
        )
        if sessions or first_time:
            answer = QMessageBox.question(
                parent,
                t("Switch Claude Desktop to {email}?", email=target.email),
                "\n\n".join(lines),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        self._desktop_busy = True
        self.tray.notify("Claude Usage Bar", t("Switching Claude Desktop…"))

        def work() -> None:
            try:
                desktop_app.close(data_dir)
                desktop_swap.swap(self.state_dir, data_dir, current, account_id)
                desktop_app.start(install)
            except (desktop_app.DesktopAppError, desktop_swap.SwapError, OSError) as exc:
                log.warning("desktop switch failed: %s", exc)
                with suppress(desktop_app.DesktopAppError):
                    desktop_app.start(install)  # whatever account it is on, reopen it
                self.desktop_switched.emit(account_id, str(exc))
                return
            self.desktop_switched.emit(account_id, "")

        threading.Thread(target=work, daemon=True).start()

    def _cycle_desktop(self) -> None:
        """Hotkey: the next saved account after the one Claude Desktop is on."""
        accounts = self.accounts.list()
        if len(accounts) < 2:
            return
        ids = [a.id for a in accounts]
        index = ids.index(self._desktop_id) if self._desktop_id in ids else -1
        self._switch_desktop(ids[(index + 1) % len(ids)])

    def _ask_desktop_account(self, data_dir: Path) -> str | None:
        """The first switch: which saved account is the desktop app signed in with."""
        accounts = self.accounts.list()
        emails = [a.email for a in accounts]
        parent = self._accounts_dialog if self._accounts_dialog else None
        email, ok = QInputDialog.getItem(
            parent,
            t("Claude Desktop"),
            t("Which account is Claude Desktop signed in with now?"),
            emails,
            0,
            False,
        )
        if not ok:
            return None
        chosen = accounts[emails.index(email)]
        desktop_swap.set_current_account(data_dir, chosen.id)
        self._desktop_id = chosen.id
        self._update_account_ui()
        return chosen.id

    def _on_desktop_switched(self, account_id: str, error: str) -> None:
        self._desktop_busy = False
        if error:
            message = t("Could not switch Claude Desktop: {error}", error=error)
        else:
            self._desktop_id = account_id
            account = self.accounts.get(account_id)
            email = account.email if account else ""
            message = t("Claude Desktop is now on {email}.", email=email)
        self.tray.notify("Claude Usage Bar", message)
        self._update_account_ui()
        if error:  # it may have been undone or half-done: read the marker again
            threading.Thread(target=self._load_desktop_state, daemon=True).start()

    def _on_remove_account(self, account_id: str) -> None:
        account = self.accounts.get(account_id)
        if account is None:
            return
        question = t("Remove {email} from the bar?", email=account.email)
        answer = QMessageBox.question(self._accounts_dialog, t("Remove"), question)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.accounts.remove(account_id)
        except CredentialsError as exc:
            log.warning("could not remove account: %s", exc)
            return
        if self.config.display_account == account_id:
            self._show_account("")
        if self._pending_switch == account_id:
            self._cancel_pending_switch()
        self._update_account_ui()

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
