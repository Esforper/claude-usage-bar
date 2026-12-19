"""All the painting. Keeping it here means the widgets stay about behaviour and
the tray icon, tooltip and detail panel can reuse the exact same bar drawing.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap

from ..core.models import ConnectionState, UsageSnapshot
from ..i18n import percent as percent_text
from .theme import (
    CONTAINER_INSET_Y,
    CONTAINER_RADIUS,
    Metrics,
    Palette,
    container_colors,
    container_inset,
    state_color,
)

#: Text boxes are taller than the bar they label so the glyphs are never clipped
#: by their own layout box; both are centred on their bar, so the extra height
#: spills evenly and costs nothing.
WEEKLY_TEXT_HEIGHT = 14
MAIN_TEXT_HEIGHT = 18

UI_FONT_FAMILIES = ["Segoe UI Variable Text", "Segoe UI", "sans-serif"]


def ui_font(pixel_size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(UI_FONT_FAMILIES)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    return font


def draw_rounded_bar(
    painter: QPainter,
    rect: QRectF,
    fraction: float,
    fill: QColor,
    track: QColor,
) -> None:
    """Track plus fill, both pill-shaped.

    A tiny non-zero fraction still gets a full round cap - a 1px sliver reads as
    a rendering artefact rather than as "barely any usage".
    """
    radius = rect.height() / 2.0
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(track)
    painter.drawRoundedRect(rect, radius, radius)

    if fraction <= 0.0:
        return
    width = max(rect.height(), rect.width() * min(1.0, fraction))
    filled = QRectF(rect.left(), rect.top(), width, rect.height())
    painter.setBrush(fill)
    painter.drawRoundedRect(filled, radius, radius)


def draw_time_marker(
    painter: QPainter,
    rect: QRectF,
    fraction: float | None,
    color: QColor,
    *,
    overhang: float = 2.0,
) -> None:
    """A thin upright line at how far through the window we are, like the
    marker on Claude's own usage page. Usage past it is ahead of an even pace."""
    if fraction is None:
        return
    x = rect.left() + rect.width() * max(0.0, min(1.0, fraction))
    width = max(1.5, rect.height() * 0.18)
    marker = QRectF(x - width / 2, rect.top() - overhang, width, rect.height() + overhang * 2)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(marker, width / 2, width / 2)


def draw_container(painter: QPainter, metrics: Metrics, style: str) -> None:
    """Optional chip behind the bars, so the widget looks placed, not pasted."""
    fill, border = container_colors(style)
    if fill is None:
        return
    # Never inset past the bars themselves: a canvas short enough that the chip
    # would cut into them gets a flush chip instead of a clipped one.
    inset = min(CONTAINER_INSET_Y, max(0, metrics.top - 1))
    rect = QRectF(0, inset, metrics.width, metrics.height - inset * 2)
    radius = min(CONTAINER_RADIUS, rect.height() / 2.0)

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawRoundedRect(rect, radius, radius)
    if border is not None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(border)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def render_bar(
    painter: QPainter,
    metrics: Metrics,
    palette: Palette,
    snapshot: UsageSnapshot,
    *,
    hovered: bool = False,
    show_weekly_percent: bool = True,
    show_percent_text: bool = True,
    background_style: str = "auto",
) -> None:
    """The taskbar widget: thin weekly bar above, thick 5-hour bar below."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    draw_container(painter, metrics, background_style)

    track = palette.track_hover if hovered else palette.track
    # Each window carries its own colour: a 5-hour window in the red should not
    # make a comfortable weekly window look alarming. The tooltip does the same.
    color = state_color(snapshot.state, snapshot.five_hour.severity, palette)
    weekly_color = QColor(state_color(snapshot.state, snapshot.seven_day.severity, palette))
    weekly_color.setAlphaF(weekly_color.alphaF() * 0.65)

    # The container spans the whole widget, so everything in front of it pulls in
    # by the same inset. Skipping this is what let the corner radius eat into the
    # weekly percentage and pushed the bars against the chip's round caps.
    inset = container_inset(background_style)
    span = metrics.width - inset * 2
    track_width = metrics.track_width(span) if show_percent_text else span

    weekly_rect = QRectF(inset, metrics.weekly_y, track_width, metrics.weekly_height)
    draw_rounded_bar(
        painter, weekly_rect, snapshot.seven_day.fraction, weekly_color, track
    )

    main_rect = QRectF(inset, metrics.main_y, track_width, metrics.main_height)
    draw_rounded_bar(painter, main_rect, snapshot.five_hour.fraction, color, track)

    if snapshot.has_data:
        marker = QColor(palette.text)
        marker.setAlphaF(0.9)
        draw_time_marker(
            painter, weekly_rect, snapshot.seven_day.elapsed_fraction(), marker, overhang=1.0
        )
        draw_time_marker(painter, main_rect, snapshot.five_hour.elapsed_fraction(), marker)

    if not show_percent_text:
        return

    text_left = inset + track_width + metrics.text_gap
    text_rect_w = metrics.width - inset - text_left
    align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

    def text_box(bar_y: int, bar_height: int, box_height: int) -> QRectF:
        """A box centred on the bar it labels, not merely level with it."""
        center = bar_y + bar_height / 2.0
        return QRectF(text_left, center - box_height / 2.0, text_rect_w, box_height)

    if show_weekly_percent:
        painter.setPen(palette.text_muted)
        painter.setFont(ui_font(10))
        painter.drawText(
            text_box(metrics.weekly_y, metrics.weekly_height, WEEKLY_TEXT_HEIGHT),
            align,
            _percent_label(snapshot, snapshot.seven_day.percent),
        )

    painter.setPen(palette.text)
    painter.setFont(ui_font(12, QFont.Weight.DemiBold))
    painter.drawText(
        text_box(metrics.main_y, metrics.main_height, MAIN_TEXT_HEIGHT),
        align,
        _percent_label(snapshot, snapshot.five_hour.percent),
    )


def _percent_label(snapshot: UsageSnapshot, value: float) -> str:
    if snapshot.state is ConnectionState.AUTH_EXPIRED:
        return "!"
    if not snapshot.has_data:
        return "—"  # never 0%, which would read as "nothing used yet"
    return percent_text(value)


def render_mini_bars(
    painter: QPainter,
    rect: QRectF,
    fraction: float,
    fill: QColor,
    track: QColor,
    height: float = 6.0,
    *,
    marker: float | None = None,
    marker_color: QColor | None = None,
) -> None:
    """Single bar used inside the tooltip and the detail panel, with the
    elapsed-time marker when `marker` is given."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    bar = QRectF(rect.left(), rect.top(), rect.width(), height)
    draw_rounded_bar(painter, bar, fraction, fill, track)
    if marker is not None:
        draw_time_marker(painter, bar, marker, marker_color or QColor(255, 255, 255, 230))


def render_tray_icon(
    snapshot: UsageSnapshot,
    palette: Palette,
    size: int = 32,
) -> QPixmap:
    """Live-drawn tray glyph: a filled rounded square for the 5-hour window with
    a thin weekly stripe on top. Colour follows severity, so the icon alone says
    whether anything needs attention.
    """
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)

    five_color = state_color(snapshot.state, snapshot.five_hour.severity, palette)
    weekly_color = state_color(snapshot.state, snapshot.seven_day.severity, palette)
    unit = size / 32.0
    empty = QColor(255, 255, 255, 46)

    # Weekly stripe on top, 5-hour body below - the same hierarchy as the bar,
    # but the body fills bottom-up so it stays readable when shrunk to 16px.
    stripe_h = 3.5 * unit
    stripe = QRectF(3 * unit, 3.5 * unit, size - 6 * unit, stripe_h)
    painter.setBrush(empty)
    painter.drawRoundedRect(stripe, stripe_h / 2, stripe_h / 2)
    weekly = snapshot.seven_day.fraction
    if weekly > 0:
        filled = QRectF(
            stripe.left(), stripe.top(), max(stripe_h, stripe.width() * weekly), stripe_h
        )
        painter.setBrush(weekly_color)
        painter.drawRoundedRect(filled, stripe_h / 2, stripe_h / 2)

    body_top = stripe.bottom() + 2.5 * unit
    body = QRectF(3 * unit, body_top, size - 6 * unit, size - body_top - 3 * unit)
    radius = 5 * unit
    painter.setBrush(empty)
    painter.drawRoundedRect(body, radius, radius)

    fraction = snapshot.five_hour.fraction
    if fraction > 0:
        fill_height = body.height() * fraction
        painter.save()
        painter.setClipRect(
            QRectF(body.left(), body.bottom() - fill_height, body.width(), fill_height)
        )
        painter.setBrush(five_color)
        painter.drawRoundedRect(body, radius, radius)
        painter.restore()

    painter.end()
    return pixmap
