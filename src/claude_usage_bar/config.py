"""User settings, stored next to the logs in %APPDATA%\\ClaudeUsageBar.

Loading is deliberately forgiving: an unknown key from a newer version is
dropped, a bad value falls back to the default, and a corrupt file is replaced
rather than crashing startup.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

#: Kept here rather than imported from ui.theme so config stays Qt-free.
BACKGROUND_STYLES = ("auto", "panel", "sunken")
LANGUAGES = ("en", "tr")
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")

log = logging.getLogger(__name__)

APP_DIR_NAME = "ClaudeUsageBar"


def state_dir() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / ".config"
    path = root / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return state_dir() / "config.json"


@dataclass
class Config:
    #: 60s is deliberate. The limits move slowly and the endpoint answers 429 if
    #: polled hard; a faster bar buys nothing and risks going stale instead.
    poll_interval_sec: int = 60
    bar_width: int = 240
    bar_height: int = 48
    margin: int = 12

    #: "embedded" parents the window into the taskbar, "floating" keeps it above.
    embed_mode: str = "embedded"
    theme: str = "semantic"

    #: UI language. English is the source language; "tr" adds the Turkish
    #: catalogue on top. Log files stay English whatever this says - they are
    #: read by whoever is debugging, not by whoever is using the bar.
    language: str = "en"

    show_percent_text: bool = True
    show_weekly_percent: bool = True

    #: "auto" sits flush with the taskbar, "panel"/"sunken" draw a container
    #: behind the bars, or any "#RRGGBB" for a solid colour.
    #:
    #: The chip is the default: it frames the bars instead of leaving them
    #: floating on the taskbar. It only works because it is sized from the
    #: canvas edges - an earlier build sized it from the bars and left a dark
    #: band above and below it, which is what made it read as pasted on.
    background_style: str = "panel"

    #: Bar minimised to the tray; the tray icon keeps updating either way.
    hidden: bool = False

    #: Off by default - the bar is already glanceable, and a toast every time a
    #: threshold is crossed interrupts more than it informs.
    notify_enabled: bool = False
    notify_thresholds: list[int] = field(default_factory=lambda: [80, 95])

    #: True disables our token renewal entirely. See core/credentials.py.
    read_only_credentials: bool = False

    #: Saved account whose usage the bar shows; "" follows whichever account
    #: Claude Code is signed in with. See core/accounts.py.
    display_account: str = ""

    def clamp(self) -> Config:
        self.poll_interval_sec = max(15, min(600, int(self.poll_interval_sec)))
        self.bar_width = max(120, min(600, int(self.bar_width)))
        self.bar_height = max(24, min(80, int(self.bar_height)))
        self.margin = max(0, min(200, int(self.margin)))
        if self.embed_mode not in ("embedded", "floating"):
            self.embed_mode = "embedded"
        if self.theme not in ("semantic", "claude"):
            self.theme = "semantic"
        if self.language not in LANGUAGES:
            self.language = "en"
        style = str(self.background_style).strip()
        if style not in BACKGROUND_STYLES and not _HEX_COLOR.fullmatch(style):
            style = "panel"
        self.background_style = style
        thresholds = sorted(
            {int(v) for v in self.notify_thresholds if 1 <= int(v) <= 100}
        )
        self.notify_thresholds = thresholds or [80, 95]
        self.display_account = str(self.display_account or "")
        return self

    @classmethod
    def load(cls, path: Path | None = None) -> Config:
        path = path or config_path()
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("settings file unreadable, falling back to defaults: %s", exc)
            return cls()
        if not isinstance(raw, dict):
            return cls()

        known = {f.name for f in fields(cls)}
        kwargs = {}
        for key, value in raw.items():
            if key not in known:
                continue  # forward compatible: ignore keys we do not know
            kwargs[key] = value
        try:
            return cls(**kwargs).clamp()
        except (TypeError, ValueError) as exc:
            log.warning("invalid settings values: %s", exc)
            return cls()

    def save(self, path: Path | None = None) -> None:
        path = path or config_path()
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("ayarlar kaydedilemedi: %s", exc)
