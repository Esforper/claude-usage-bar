"""Colours and layout metrics for the bar.

Two palettes ship. `semantic` is the default: a quota reads faster in
green/amber/red than in a brand colour, because the colour itself carries the
"am I in trouble" signal. `claude` keeps Claude's coral for the normal range and
only escalates when it matters.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor

from ..core.models import ConnectionState, Severity


@dataclass(frozen=True)
class Palette:
    normal: QColor
    warning: QColor
    critical: QColor
    track: QColor
    track_hover: QColor
    text: QColor
    text_muted: QColor
    disabled: QColor
    panel_bg: QColor
    panel_border: QColor
    panel_text: QColor
    panel_muted: QColor

    def for_severity(self, severity: Severity) -> QColor:
        return {
            Severity.NORMAL: self.normal,
            Severity.WARNING: self.warning,
            Severity.CRITICAL: self.critical,
        }[severity]


_PANEL = {
    "panel_bg": QColor(28, 28, 30, 244),
    "panel_border": QColor(255, 255, 255, 28),
    "panel_text": QColor(255, 255, 255, 232),
    "panel_muted": QColor(255, 255, 255, 140),
}

#: Optional container drawn behind the bars so the widget reads as a deliberate
#: chip rather than two pills floating on the taskbar. Composited over the
#: sampled taskbar colour, so these are deltas, not absolute colours.
CONTAINER_RAISED = QColor(255, 255, 255, 16)
CONTAINER_SUNKEN = QColor(0, 0, 0, 90)
CONTAINER_BORDER = QColor(255, 255, 255, 22)
CONTAINER_RADIUS = 12
#: Horizontal breathing room *inside* the container. The chip spans the whole
#: widget, so this is taken off the content: without it the bars touch the round
#: caps and the corner radius clips the percent text.
CONTAINER_PAD_X = 8
#: The chip is measured *in from the canvas edges*, not out from the bars.
#:
#: The canvas is already held clear of the taskbar's own top and bottom edge by
#: `TASKBAR_EDGE_INSET`, so anchoring the chip to the canvas keeps a constant
#: gap whatever the taskbar height, and the chip can never be asked for pixels
#: we do not own. Sizing it from the content instead left the chip floating in
#: the middle of the taskbar with a dark band above and below it.
CONTAINER_INSET_Y = 3

SEMANTIC = Palette(
    normal=QColor(0x3F, 0xB9, 0x50),
    warning=QColor(0xE3, 0xB3, 0x41),
    critical=QColor(0xF8, 0x51, 0x49),
    track=QColor(255, 255, 255, 26),
    track_hover=QColor(255, 255, 255, 41),
    text=QColor(255, 255, 255, 220),
    text_muted=QColor(255, 255, 255, 130),
    disabled=QColor(0x8B, 0x94, 0x9E),
    **_PANEL,
)

CLAUDE = Palette(
    normal=QColor(0xD9, 0x77, 0x57),
    warning=QColor(0xE3, 0xB3, 0x41),
    critical=QColor(0xF8, 0x51, 0x49),
    track=QColor(255, 255, 255, 26),
    track_hover=QColor(255, 255, 255, 41),
    text=QColor(255, 255, 255, 220),
    text_muted=QColor(255, 255, 255, 130),
    disabled=QColor(0x8B, 0x94, 0x9E),
    **_PANEL,
)

PALETTES = {"semantic": SEMANTIC, "claude": CLAUDE}


def palette(name: str) -> Palette:
    return PALETTES.get(name, SEMANTIC)


@dataclass(frozen=True)
class Metrics:
    """Vertical stack inside the 48px taskbar: 14 / 4 / 5 / 10 / 15.

    The 19px block of bars sits inside the shell's own content band. Measured on
    the Windows 11 taskbar, the tallest thing the shell draws is the two-line
    clock, spanning y+12..y+36; the tray glyphs sit inside that. The bars stay
    within those edges and the percent column - which needs more height than a
    bar does - fills the band out, so the widget reads as part of the taskbar.

    An earlier build made the 5-hour bar 16px, four times the weekly stripe.
    Centred it still fit, but at a low reading it painted a wide empty slab that
    dominated the taskbar, and the thin stripe above read as detached from it.
    10px keeps the 5-hour window clearly dominant without the slab.
    """

    width: int = 240
    height: int = 48
    weekly_height: int = 4
    main_height: int = 10
    gap: int = 5
    #: Wide enough for "%100" in the 12px demi-bold face, with slack.
    text_width: int = 40
    text_gap: int = 10

    @property
    def content_height(self) -> int:
        return self.weekly_height + self.gap + self.main_height

    @property
    def top(self) -> int:
        return max(0, (self.height - self.content_height) // 2)

    def track_width(self, available: int | None = None) -> int:
        """Bar width once the percent column is reserved out of `available`.

        `available` is the width the bars actually get, which is narrower than
        the widget when a container is drawn behind them - see `container_inset`.
        """
        span = self.width if available is None else available
        return max(40, span - self.text_width - self.text_gap)

    @property
    def weekly_y(self) -> int:
        return self.top

    @property
    def main_y(self) -> int:
        return self.top + self.weekly_height + self.gap


#: How much the whole widget dims when the reading is no longer fresh.
STALE_OPACITY = 0.55

#: Presets offered in the right-click menu. Keyed by an English identifier that
#: doubles as the translation key, so the menu label follows the language while
#: the stored config value stays a plain number.
WIDTH_PRESETS = {"Narrow": 160, "Normal": 240, "Wide": 320}


def state_color(state: ConnectionState, severity: Severity, pal: Palette) -> QColor:
    """Connection trouble outranks the usage colour: grey beats green."""
    if state in (ConnectionState.AUTH_EXPIRED, ConnectionState.NO_CREDENTIALS):
        return pal.disabled
    return pal.for_severity(severity)


#: Named background styles offered in settings, plus any "#RRGGBB" the user types.
BACKGROUND_STYLES = ("auto", "panel", "sunken")


def container_colors(style: str) -> tuple[QColor | None, QColor | None]:
    """Fill and border for the container behind the bars.

    "auto" draws nothing, leaving the widget flush with the taskbar. A literal
    "#RRGGBB" paints that colour solid, for when the sampled taskbar colour is
    not what the user wants sitting behind the bars.
    """
    if style == "panel":
        return CONTAINER_RAISED, CONTAINER_BORDER
    if style == "sunken":
        return CONTAINER_SUNKEN, None
    if style.startswith("#"):
        color = QColor(style)
        return (color, None) if color.isValid() else (None, None)
    return None, None


def container_inset(style: str) -> int:
    """How far the bars and the percent column pull in from the widget edges.

    Zero when nothing is drawn behind them: flush on the taskbar there is no
    edge to clear, and insetting would only make the bar look short of its box.
    """
    fill, _ = container_colors(style)
    return CONTAINER_PAD_X if fill is not None else 0
