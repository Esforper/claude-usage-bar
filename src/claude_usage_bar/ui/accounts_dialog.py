"""Accounts window: every saved Claude account with its usage, which one Claude
Code is signed in with, which one the bar shows, and the buttons to change both.

The window only displays and asks; the app performs every change and calls
`set_accounts` again, so there is one place that decides what is true.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.accounts import Account
from ..core.credentials import CredentialStore
from ..core.models import ConnectionState, UsageSnapshot
from ..core.poller import PollResult, PollTask
from ..i18n import percent as percent_text
from ..i18n import t
from . import theme
from .detail_panel import LimitRow
from .settings_dialog import DIALOG_STYLE, HINT_STYLE
from .theme import Palette

ROW_STYLE = """
QFrame#row {
    background: rgba(255,255,255,0.04);
    border: 1px solid rgba(255,255,255,0.10);
    border-radius: 8px;
}
"""
EMAIL_STYLE = "color: rgba(255,255,255,0.95); font-size: 13px; font-weight: 600;"
BADGE_STYLE = (
    "color: #0b0b0b; background: {bg}; border-radius: 4px;"
    " padding: 1px 6px; font-size: 10px; font-weight: 600;"
)
USAGE_STYLE = "color: rgba(255,255,255,0.80); font-size: 12px;"
DISABLED_STYLE = """
QPushButton:disabled {
    background: rgba(255,255,255,0.03);
    border-color: rgba(255,255,255,0.06);
    color: rgba(255,255,255,0.30);
}
"""
ACTIVE_BADGE = "#7dd38a"
BAR_BADGE = "#9ab8ff"
DESKTOP_BADGE = "#e0b46c"

INTRO = (
    "Add account… signs in without touching the session Claude Code is using.\n"
    "Making an account active signs the terminal Claude Code in with it.\n"
    "Switch Claude Desktop closes the desktop app and reopens it as that account;\n"
    "the first time, sign in there once. Never use Log out inside Claude."
)


def usage_text(snapshot: UsageSnapshot | None) -> str:
    if snapshot is None:
        return t("loading…")
    if not snapshot.has_data:
        return snapshot.error or snapshot.state.value
    five, seven = snapshot.five_hour, snapshot.seven_day
    text = (
        f"{t('5-hour')} {percent_text(five.percent)} ({five.reset_text()})"
        f"   ·   {t('Weekly')} {percent_text(seven.percent)} ({seven.reset_text()})"
    )
    if snapshot.state is not ConnectionState.OK and snapshot.error:
        text += f"\n{snapshot.error}"
    return text


class _AccountRow(QFrame):
    def __init__(self, dialog: AccountsDialog, account: Account) -> None:
        super().__init__()
        self.setObjectName("row")
        self.setStyleSheet(ROW_STYLE)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)

        text = QVBoxLayout()
        text.setSpacing(4)
        head = QHBoxLayout()
        email = QLabel(account.email)
        email.setStyleSheet(EMAIL_STYLE)
        head.addWidget(email)
        if account.id == dialog.active_id:
            head.addWidget(_badge(t("Active in Claude Code"), ACTIVE_BADGE))
        if account.id == dialog.display_id:
            head.addWidget(_badge(t("On the bar"), BAR_BADGE))
        if account.id == dialog.desktop_id:
            head.addWidget(_badge(t("In Claude Desktop"), DESKTOP_BADGE))
        head.addStretch(1)
        text.addLayout(head)

        plan = QLabel(account.plan or "")
        plan.setStyleSheet(HINT_STYLE)
        text.addWidget(plan)
        self.usage = _UsageView(dialog.bar_palette)
        self.usage.set_snapshot(dialog.usage.get(account.id))
        text.addWidget(self.usage)
        layout.addLayout(text, 1)

        buttons = QVBoxLayout()
        buttons.setSpacing(4)
        for label, signal, enabled in (
            (t("Show on bar"), dialog.show_on_bar_requested, account.id != dialog.display_id),
            (t("Make active"), dialog.make_active_requested, account.id != dialog.active_id),
            (
                t("Switch Claude Desktop"),
                dialog.open_desktop_requested,
                account.id != dialog.desktop_id,
            ),
            (t("Remove"), dialog.remove_requested, account.id != dialog.active_id),
        ):
            button = QPushButton(label)
            button.setEnabled(enabled)
            button.clicked.connect(lambda _=False, s=signal, i=account.id: s.emit(i))
            buttons.addWidget(button)
        layout.addLayout(buttons)


class _UsageView(QWidget):
    """The same bars as the detail panel, elapsed-time marker included: the
    5-hour window and the weekly one, or a line saying why there are none."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(4)
        self.five_hour = LimitRow(palette, self)
        self.seven_day = LimitRow(palette, self)
        self.note = QLabel("")
        self.note.setStyleSheet(USAGE_STYLE)
        self.note.setWordWrap(True)
        for widget in (self.five_hour, self.seven_day, self.note):
            layout.addWidget(widget)
        self.setMinimumWidth(320)

    def set_snapshot(self, snapshot: UsageSnapshot | None) -> None:
        has_data = snapshot is not None and snapshot.has_data
        self.five_hour.setVisible(has_data)
        self.seven_day.setVisible(has_data)
        if has_data:
            greyed = snapshot.state in (
                ConnectionState.AUTH_EXPIRED,
                ConnectionState.NO_CREDENTIALS,
            )
            self.five_hour.set_window(snapshot.five_hour, greyed=greyed, has_data=True)
            self.seven_day.set_window(snapshot.seven_day, greyed=greyed, has_data=True)
        note = ""
        if snapshot is None:
            note = t("loading…")
        elif not snapshot.has_data:
            note = snapshot.error or snapshot.state.value
        elif snapshot.state is not ConnectionState.OK and snapshot.error:
            note = snapshot.error
        self.note.setText(note)
        self.note.setVisible(bool(note))


def _badge(text: str, color: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(BADGE_STYLE.format(bg=color))
    return label


class AccountsDialog(QDialog):
    show_on_bar_requested = Signal(str)
    make_active_requested = Signal(str)
    open_desktop_requested = Signal(str)
    remove_requested = Signal(str)
    add_account_requested = Signal()
    cancel_pending_requested = Signal()
    usage_fetched = Signal(str, object)  # account id, fresh UsageSnapshot

    def __init__(
        self,
        store_for: Callable[[str], CredentialStore],
        parent: QWidget | None = None,
        *,
        palette: Palette | None = None,
    ) -> None:
        super().__init__(parent)
        self.bar_palette = palette or theme.palette("dark")
        self.setWindowTitle(t("Claude Usage Bar - Accounts"))
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setStyleSheet(DIALOG_STYLE + DISABLED_STYLE)
        self.setMinimumWidth(620)

        self._store_for = store_for
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._tasks: dict[str, PollTask] = {}
        self._rows: dict[str, _AccountRow] = {}
        self.accounts: list[Account] = []
        self.active_id: str | None = None
        self.display_id: str | None = None
        self.desktop_id: str | None = None
        self.usage: dict[str, UsageSnapshot] = {}

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        intro = QLabel(t(INTRO))
        intro.setStyleSheet(HINT_STYLE)
        layout.addWidget(intro)

        self._pending = QWidget()
        pending_layout = QHBoxLayout(self._pending)
        pending_layout.setContentsMargins(0, 0, 0, 0)
        self._pending_text = QLabel("")
        self._pending_text.setStyleSheet(USAGE_STYLE)
        self._pending_text.setWordWrap(True)
        cancel = QPushButton(t("Cancel pending switch"))
        cancel.clicked.connect(self.cancel_pending_requested.emit)
        pending_layout.addWidget(self._pending_text, 1)
        pending_layout.addWidget(cancel)
        self._pending.hide()
        layout.addWidget(self._pending)

        self._list = QVBoxLayout()
        self._list.setSpacing(8)
        layout.addLayout(self._list)

        footer = QHBoxLayout()
        add = QPushButton(t("Add account…"))
        add.clicked.connect(self.add_account_requested.emit)
        refresh = QPushButton(t("Refresh now"))
        refresh.clicked.connect(self.refresh_usage)
        close = QPushButton(t("Close"))
        close.clicked.connect(self.close)
        footer.addWidget(add)
        footer.addWidget(refresh)
        footer.addStretch(1)
        footer.addWidget(close)
        layout.addLayout(footer)

    # ------------------------------------------------------------------ state

    def set_accounts(
        self,
        accounts: list[Account],
        *,
        active_id: str | None,
        display_id: str | None,
        pending_email: str | None,
        desktop_id: str | None = None,
    ) -> None:
        self.accounts = accounts
        self.desktop_id = desktop_id
        self.active_id = active_id
        self.display_id = display_id
        known = {a.id for a in accounts}
        self.usage = {k: v for k, v in self.usage.items() if k in known}

        if pending_email:
            self._pending_text.setText(
                t(
                    "Waiting for terminal sessions to end, then switching to {email}.",
                    email=pending_email,
                )
            )
        self._pending.setVisible(bool(pending_email))
        self._rebuild()

    def set_usage(self, account_id: str, snapshot: UsageSnapshot) -> None:
        self.usage[account_id] = snapshot
        row = self._rows.get(account_id)
        if row is not None:
            row.usage.set_snapshot(snapshot)

    def refresh_usage(self) -> None:
        """Fetch every account except the one on the bar, which the poller keeps
        current - asking twice would only bring the rate limit closer."""
        for account in self.accounts:
            if account.id == self.display_id or account.id in self._tasks:
                continue
            task = PollTask(self._store_for(account.id))
            task.signals.done.connect(
                lambda result, i=account.id: self._on_result(i, result)
            )
            self._tasks[account.id] = task
            self._pool.start(task)

    def _on_result(self, account_id: str, result: PollResult) -> None:
        self._tasks.pop(account_id, None)
        previous = self.usage.get(account_id)
        if result.snapshot is not None:
            snapshot = result.snapshot
            self.usage_fetched.emit(account_id, snapshot)
        elif previous is not None and previous.has_data:
            snapshot = previous.with_state(ConnectionState.STALE, t("last known values"))
        else:
            snapshot = UsageSnapshot.empty(result.state, result.error)
        self.set_usage(account_id, snapshot)

    # ----------------------------------------------------------------- layout

    def _rebuild(self) -> None:
        while self._list.count():
            item = self._list.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self._rows.clear()
        if not self.accounts:
            empty = QLabel(t("No saved accounts yet. Run `claude /login` once."))
            empty.setStyleSheet(USAGE_STYLE)
            self._list.addWidget(empty)
        for account in self.accounts:
            row = _AccountRow(self, account)
            self._rows[account.id] = row
            self._list.addWidget(row)
        self.adjustSize()
