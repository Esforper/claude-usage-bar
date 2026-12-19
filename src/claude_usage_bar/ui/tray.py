"""Tray icon and the shared right-click menu.

The same menu is shown from the tray and from the bar, so hiding the bar never
strands the user: the tray icon stays, keeps updating, and offers every action.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from ..core.models import ConnectionState, UsageSnapshot, humanize_age
from ..i18n import percent as percent_text
from ..i18n import t
from . import bars
from .theme import WIDTH_PRESETS, Palette

#: Kept as English source strings and passed through `t()` at render time - the
#: module is imported before the configured language has been applied.
STATE_HINTS = {
    ConnectionState.STALE: "last known values",
    ConnectionState.OFFLINE: "offline",
    ConnectionState.AUTH_EXPIRED: "session waiting to be renewed",
    ConnectionState.NO_CREDENTIALS: "sign in with Claude Code",
}


class TrayIcon(QObject):
    refresh_requested = Signal()
    toggle_bar_requested = Signal()
    settings_requested = Signal()
    quit_requested = Signal()
    mode_selected = Signal(str)  # "embedded" | "floating"
    width_selected = Signal(int)
    autostart_toggled = Signal(bool)
    account_selected = Signal(str)  # account id, "" for "follow Claude Code"
    accounts_requested = Signal()
    add_account_requested = Signal()
    desktop_requested = Signal(str)  # account id to switch Claude Desktop to
    activated = Signal()

    def __init__(
        self,
        palette: Palette,
        *,
        embed_mode: str,
        bar_width: int,
        autostart: bool,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._snapshot = UsageSnapshot.empty(ConnectionState.OK)
        self._bar_hidden = False

        self._tray = QSystemTrayIcon(parent if isinstance(parent, QWidget) else None)
        self._tray.setIcon(QIcon(bars.render_tray_icon(self._snapshot, palette)))
        self._tray.activated.connect(self._on_activated)

        # Kept so the menu can be rebuilt when the language changes.
        self._embed_mode = embed_mode
        self._bar_width = bar_width
        self._autostart = autostart
        self._accounts: list[tuple[str, str]] = []
        self._display_account = ""
        self._desktop_account = ""

        self._menu = QMenu()
        self._build_menu(embed_mode, bar_width, autostart)
        self._tray.setContextMenu(self._menu)

    # ------------------------------------------------------------------- menu

    def _build_menu(self, embed_mode: str, bar_width: int, autostart: bool) -> None:
        menu = self._menu
        menu.clear()  # rebuilt from scratch whenever the language changes

        act_refresh = QAction(t("Refresh now"), menu)
        act_refresh.triggered.connect(self.refresh_requested.emit)
        menu.addAction(act_refresh)
        menu.addSeparator()

        self._act_toggle = QAction(t("Minimise to tray"), menu)
        self._act_toggle.triggered.connect(self.toggle_bar_requested.emit)
        menu.addAction(self._act_toggle)

        view_menu = menu.addMenu(t("View"))
        self._mode_group = QActionGroup(view_menu)
        self._mode_group.setExclusive(True)
        for value, label in (("embedded", "Embedded"), ("floating", "Floating")):
            action = QAction(t(label), view_menu, checkable=True)
            # The mode travels as action data, never read back off the label:
            # a translated label would not match on the next language change.
            action.setData(value)
            action.setChecked(embed_mode == value)
            action.triggered.connect(lambda _checked, v=value: self.mode_selected.emit(v))
            self._mode_group.addAction(action)
            view_menu.addAction(action)

        width_menu = menu.addMenu(t("Width"))
        self._width_group = QActionGroup(width_menu)
        self._width_group.setExclusive(True)
        for label, value in WIDTH_PRESETS.items():
            action = QAction(t(label), width_menu, checkable=True)
            action.setData(value)
            action.setChecked(bar_width == value)
            action.triggered.connect(lambda _checked, v=value: self.width_selected.emit(v))
            self._width_group.addAction(action)
            width_menu.addAction(action)

        self._account_menu = menu.addMenu(t("Account"))
        self._desktop_menu = menu.addMenu(t("Claude Desktop (Ctrl+Alt+F8)"))
        self._fill_account_menu()

        menu.addSeparator()
        act_settings = QAction(t("Settings…"), menu)
        act_settings.triggered.connect(self.settings_requested.emit)
        menu.addAction(act_settings)

        self._act_autostart = QAction(t("Start with Windows"), menu, checkable=True)
        self._act_autostart.setChecked(autostart)
        self._act_autostart.toggled.connect(self.autostart_toggled.emit)
        menu.addAction(self._act_autostart)

        menu.addSeparator()
        act_quit = QAction(t("Quit"), menu)
        act_quit.triggered.connect(self.quit_requested.emit)
        menu.addAction(act_quit)
        self._act_toggle.setText(t("Show bar") if self._bar_hidden else t("Minimise to tray"))

    def _fill_account_menu(self) -> None:
        """'Active account' follows Claude Code; each saved account pins one."""
        menu = self._account_menu
        menu.clear()
        group = QActionGroup(menu)
        group.setExclusive(True)
        choices = [("", t("Active account (Claude Code)")), *self._accounts]
        for account_id, label in choices:
            action = QAction(label, menu, checkable=True)
            action.setChecked(account_id == self._display_account)
            action.triggered.connect(
                lambda _checked, v=account_id: self.account_selected.emit(v)
            )
            group.addAction(action)
            menu.addAction(action)
        menu.addSeparator()
        act_add = QAction(t("Add account…"), menu)
        act_add.triggered.connect(self.add_account_requested.emit)
        menu.addAction(act_add)
        act_accounts = QAction(t("Accounts…"), menu)
        act_accounts.triggered.connect(self.accounts_requested.emit)
        menu.addAction(act_accounts)
        self._fill_desktop_menu()

    def _fill_desktop_menu(self) -> None:
        """Switch Claude Desktop to an account; the tick marks the one it is on."""
        menu = self._desktop_menu
        menu.clear()
        group = QActionGroup(menu)
        group.setExclusive(True)
        for account_id, label in self._accounts:
            action = QAction(label, menu, checkable=True)
            action.setChecked(account_id == self._desktop_account)
            group.addAction(action)
            action.triggered.connect(
                lambda _checked=False, v=account_id: self.desktop_requested.emit(v)
            )
            menu.addAction(action)

    def set_accounts(
        self, accounts: list[tuple[str, str]], display_account: str, desktop_account: str = ""
    ) -> None:
        """`accounts` is (id, email) for every saved account."""
        self._accounts = list(accounts)
        self._display_account = display_account
        self._desktop_account = desktop_account
        self._fill_account_menu()

    @property
    def menu(self) -> QMenu:
        """Shared with the bar so both right-clicks open the same thing."""
        return self._menu

    # ------------------------------------------------------------------ state

    def show(self) -> None:
        self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def set_bar_hidden(self, hidden: bool) -> None:
        self._bar_hidden = hidden
        self._act_toggle.setText(t("Show bar") if hidden else t("Minimise to tray"))

    def set_mode(self, mode: str) -> None:
        self._embed_mode = mode
        for action in self._mode_group.actions():
            action.setChecked(action.data() == mode)

    def set_width(self, width: int) -> None:
        self._bar_width = width
        for action in self._width_group.actions():
            action.setChecked(action.data() == width)

    def retranslate(self) -> None:
        """Rebuild the menu in the current language and redo the tooltip."""
        self._build_menu(self._embed_mode, self._bar_width, self._autostart)
        self.update_snapshot(self._snapshot)

    def set_autostart(self, enabled: bool) -> None:
        self._autostart = enabled
        self._act_autostart.blockSignals(True)
        self._act_autostart.setChecked(enabled)
        self._act_autostart.blockSignals(False)

    def set_palette_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update_snapshot(self._snapshot)

    def update_snapshot(self, snapshot: UsageSnapshot) -> None:
        self._snapshot = snapshot
        self._tray.setIcon(QIcon(bars.render_tray_icon(snapshot, self._palette)))
        self._tray.setToolTip(self._tooltip(snapshot))

    def _tooltip(self, snapshot: UsageSnapshot) -> str:
        hint = STATE_HINTS.get(snapshot.state)
        if not snapshot.has_data:
            return "Claude Usage Bar\n" + t(hint or "waiting for data")
        five, seven = snapshot.five_hour, snapshot.seven_day
        lines = [
            f"{t('5-hour')}: {percent_text(five.percent)}  ({five.reset_text()})",
            f"{t('Weekly')}: {percent_text(seven.percent)}  ({seven.reset_text()})",
        ]
        lines.append(
            t(hint) if hint else t("updated {age}", age=humanize_age(snapshot.age()))
        )
        return "Claude Usage Bar\n" + "\n".join(lines)

    def notify(self, title: str, message: str) -> None:
        self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Warning, 8000)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.activated.emit()
