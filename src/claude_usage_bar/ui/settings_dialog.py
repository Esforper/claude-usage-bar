"""Settings window.

Edits a copy of the config and only emits on accept, so Cancel really cancels.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..config import Config
from ..i18n import LANGUAGES, t

DIALOG_STYLE = """
QDialog { background: #1c1c1e; }
QLabel, QCheckBox, QGroupBox { color: rgba(255,255,255,0.88); font-size: 12px; }
QGroupBox {
    border: 1px solid rgba(255,255,255,0.12);
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 10px;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QSpinBox, QComboBox, QLineEdit {
    background: rgba(255,255,255,0.06);
    border: 1px solid rgba(255,255,255,0.14);
    border-radius: 5px;
    color: rgba(255,255,255,0.92);
    padding: 4px 6px;
    min-width: 120px;
}
QPushButton {
    background: rgba(255,255,255,0.10);
    border: 1px solid rgba(255,255,255,0.16);
    border-radius: 6px;
    color: rgba(255,255,255,0.92);
    padding: 6px 16px;
}
QPushButton:hover { background: rgba(255,255,255,0.16); }
"""

HINT_STYLE = "color: rgba(255,255,255,0.50); font-size: 11px;"

READ_ONLY_HINT = (
    "While this is on the app never renews the token. If it expires\n"
    "with Claude Code closed, the bar waits until you open Claude Code."
)


class SettingsDialog(QDialog):
    settings_applied = Signal(object)  # Config
    autostart_changed = Signal(bool)

    def __init__(
        self,
        config: Config,
        *,
        autostart: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("Claude Usage Bar - Settings"))
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setStyleSheet(DIALOG_STYLE)
        self.setMinimumWidth(420)
        self._config = config

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        layout.addWidget(self._appearance_group(config))
        layout.addWidget(self._data_group(config))
        layout.addWidget(self._notify_group(config))
        layout.addWidget(self._account_group(config, autostart))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------ groups

    def _appearance_group(self, config: Config) -> QGroupBox:
        box = QGroupBox(t("Appearance"))
        form = QFormLayout(box)

        self._language = QComboBox()
        for code, name in LANGUAGES.items():
            # Each language names itself, so the entry is findable even when the
            # dialog is currently in a language the reader does not speak.
            self._language.addItem(name, code)
        index = self._language.findData(config.language)
        self._language.setCurrentIndex(max(0, index))
        form.addRow(t("Language"), self._language)

        self._mode = QComboBox()
        self._mode.addItem(t("Embedded in the taskbar"), "embedded")
        self._mode.addItem(t("Floating above the taskbar"), "floating")
        self._mode.setCurrentIndex(0 if config.embed_mode == "embedded" else 1)
        form.addRow(t("Placement"), self._mode)

        self._theme = QComboBox()
        self._theme.addItem(t("Semantic (green/amber/red)"), "semantic")
        self._theme.addItem(t("Claude coral"), "claude")
        self._theme.setCurrentIndex(0 if config.theme == "semantic" else 1)
        form.addRow(t("Colour theme"), self._theme)

        self._background = QComboBox()
        self._background.setEditable(True)
        self._background.addItem(t("Same as taskbar (invisible)"), "auto")
        self._background.addItem(t("Slightly raised panel"), "panel")
        self._background.addItem(t("Sunken / dark"), "sunken")
        index = self._background.findData(config.background_style)
        if index >= 0:
            self._background.setCurrentIndex(index)
        else:
            self._background.setCurrentText(config.background_style)
        self._background.lineEdit().setPlaceholderText(t("or #1F1F1F"))
        form.addRow(t("Bar background"), self._background)

        self._width = QSpinBox()
        self._width.setRange(120, 600)
        self._width.setSingleStep(10)
        self._width.setValue(config.bar_width)
        form.addRow(t("Bar width (px)"), self._width)

        self._margin = QSpinBox()
        self._margin.setRange(0, 200)
        self._margin.setValue(config.margin)
        form.addRow(t("Right margin (px)"), self._margin)

        self._show_percent = QCheckBox(t("Show the 5-hour percentage"))
        self._show_percent.setChecked(config.show_percent_text)
        form.addRow(self._show_percent)

        self._show_weekly = QCheckBox(t("Show the weekly percentage too"))
        self._show_weekly.setChecked(config.show_weekly_percent)
        form.addRow(self._show_weekly)
        return box

    def _data_group(self, config: Config) -> QGroupBox:
        box = QGroupBox(t("Data"))
        form = QFormLayout(box)
        self._interval = QSpinBox()
        self._interval.setRange(10, 600)
        self._interval.setSingleStep(5)
        self._interval.setSuffix(t(" s"))
        self._interval.setValue(config.poll_interval_sec)
        form.addRow(t("Refresh interval"), self._interval)
        return box

    def _notify_group(self, config: Config) -> QGroupBox:
        box = QGroupBox(t("Notifications"))
        form = QFormLayout(box)
        self._notify_enabled = QCheckBox(t("Threshold notifications on"))
        self._notify_enabled.setChecked(config.notify_enabled)
        form.addRow(self._notify_enabled)

        self._thresholds = QLineEdit(
            ", ".join(str(v) for v in config.notify_thresholds)
        )
        self._thresholds.setPlaceholderText("80, 95")
        form.addRow(t("Thresholds (%)"), self._thresholds)
        return box

    def _account_group(self, config: Config, autostart: bool) -> QGroupBox:
        box = QGroupBox(t("Account and startup"))
        layout = QVBoxLayout(box)

        self._autostart = QCheckBox(t("Start with Windows"))
        self._autostart.setChecked(autostart)
        layout.addWidget(self._autostart)

        self._read_only = QCheckBox(t("Read-only mode (never renew the token)"))
        self._read_only.setChecked(config.read_only_credentials)
        layout.addWidget(self._read_only)

        hint = QLabel(t(READ_ONLY_HINT))
        hint.setStyleSheet(HINT_STYLE)
        layout.addWidget(hint)
        return box

    # ------------------------------------------------------------------ accept

    def _parse_thresholds(self) -> list[int]:
        values: list[int] = []
        for chunk in self._thresholds.text().replace(";", ",").split(","):
            chunk = chunk.strip().rstrip("%").strip()
            if not chunk:
                continue
            try:
                value = int(chunk)
            except ValueError:
                continue
            if 1 <= value <= 100:
                values.append(value)
        return sorted(set(values)) or [80, 95]

    def _background_value(self) -> str:
        """Either one of the named styles, or a hex colour the user typed in."""
        index = self._background.currentIndex()
        text = self._background.currentText().strip()
        if index >= 0 and self._background.itemText(index) == text:
            return self._background.itemData(index)
        return text

    def _on_accept(self) -> None:
        config = Config(
            poll_interval_sec=self._interval.value(),
            bar_width=self._width.value(),
            bar_height=self._config.bar_height,
            margin=self._margin.value(),
            embed_mode=self._mode.currentData(),
            theme=self._theme.currentData(),
            language=self._language.currentData(),
            show_percent_text=self._show_percent.isChecked(),
            show_weekly_percent=self._show_weekly.isChecked(),
            background_style=self._background_value(),
            hidden=self._config.hidden,
            notify_enabled=self._notify_enabled.isChecked(),
            notify_thresholds=self._parse_thresholds(),
            read_only_credentials=self._read_only.isChecked(),
            display_account=self._config.display_account,
        ).clamp()

        self.settings_applied.emit(config)
        self.autostart_changed.emit(self._autostart.isChecked())
        self.accept()
