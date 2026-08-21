"""Rendering smoke tests.

These do not check that the bar is pretty - they check that every state paints
*something* and paints it at the right size. A crash or a blank frame in one of
the error states is otherwise only discovered on the day it happens.
"""

from __future__ import annotations

import pytest
from PySide6.QtGui import QColor

from claude_usage_bar.core.models import ConnectionState, LimitWindow, UsageSnapshot
from claude_usage_bar.ui.bars import render_tray_icon
from claude_usage_bar.ui.presenter import BarPresenter
from claude_usage_bar.ui.theme import CONTAINER_INSET_Y, Metrics, palette

ALL_STATES = list(ConnectionState)


def make_snapshot(state: ConnectionState) -> UsageSnapshot:
    if state is ConnectionState.OK:
        return UsageSnapshot(
            five_hour=LimitWindow("five_hour", "5-hour session", 64.0),
            seven_day=LimitWindow("seven_day", "Weekly limit", 40.0),
            plan="Claude Max 5x",
        )
    return UsageSnapshot.empty(state, "test")


@pytest.mark.parametrize("state", ALL_STATES, ids=[s.value for s in ALL_STATES])
def test_every_state_renders_a_frame(qt_app, state):
    presenter = BarPresenter(Metrics(), palette("semantic"))
    presenter.set_snapshot(make_snapshot(state))
    image = presenter.render()

    assert image.width() == 240
    assert image.height() == 48
    assert not image.isNull()


def test_frame_actually_has_pixels_drawn_on_it(qt_app):
    presenter = BarPresenter(Metrics(), palette("semantic"))
    presenter.set_background(QColor(28, 28, 28))
    presenter.set_snapshot(make_snapshot(ConnectionState.OK))

    image = presenter.render()
    background = image.pixelColor(2, 2)
    # The bar track sits in the middle of the widget; it must differ from the
    # sampled taskbar background or the whole thing is invisible.
    middle = image.pixelColor(60, Metrics().main_y + Metrics().main_height // 2)
    assert middle != background


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
def test_high_dpi_scaling_grows_the_frame(qt_app, scale):
    presenter = BarPresenter(Metrics(), palette("semantic"))
    presenter.set_scale(scale)
    image = presenter.render()

    assert image.width() == round(240 * scale)
    assert image.height() == round(48 * scale)


@pytest.mark.parametrize("size", [16, 20, 24, 32, 64])
def test_tray_icon_renders_at_every_size(qt_app, size):
    pixmap = render_tray_icon(make_snapshot(ConnectionState.OK), palette("semantic"), size)
    assert pixmap.width() == size
    assert not pixmap.isNull()


def test_both_themes_render(qt_app):
    for name in ("semantic", "claude"):
        presenter = BarPresenter(Metrics(), palette(name))
        presenter.set_snapshot(make_snapshot(ConnectionState.OK))
        assert not presenter.render().isNull()


def test_narrow_bar_still_renders(qt_app):
    """The 'dar' preset and the shrink-when-crowded path both go this narrow."""
    presenter = BarPresenter(Metrics(width=160), palette("semantic"))
    presenter.set_snapshot(make_snapshot(ConnectionState.OK))
    image = presenter.render()
    assert image.width() == 160


def test_settings_dialog_builds(qt_app):
    from claude_usage_bar.config import Config
    from claude_usage_bar.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(Config(), autostart=False)
    assert dialog.windowTitle().startswith("Claude Usage Bar")


def test_settings_dialog_parses_messy_threshold_input(qt_app):
    from claude_usage_bar.config import Config
    from claude_usage_bar.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(Config(), autostart=False)
    dialog._thresholds.setText(" 95% ; 80 , abc, 250, 0 ")
    assert dialog._parse_thresholds() == [80, 95]


@pytest.mark.parametrize("style", ["auto", "panel", "sunken", "#2B2B31", "bogus"])
def test_every_background_style_renders(qt_app, style):
    presenter = BarPresenter(Metrics(), palette("semantic"), background_style=style)
    presenter.set_background(QColor(28, 28, 28))
    presenter.set_snapshot(make_snapshot(ConnectionState.OK))
    image = presenter.render()
    assert not image.isNull()
    assert image.width() == 240


def test_panel_style_actually_paints_a_container(qt_app):
    """The container must differ from the taskbar colour or it does nothing."""
    taskbar = QColor(28, 28, 28)
    flush = BarPresenter(Metrics(), palette("semantic"), background_style="auto")
    panel = BarPresenter(Metrics(), palette("semantic"), background_style="panel")
    for presenter in (flush, panel):
        presenter.set_background(taskbar)
        presenter.set_snapshot(make_snapshot(ConnectionState.OK))

    # A point inside the container but outside both bars.
    probe = (4, Metrics().top - 2)
    assert flush.render().pixelColor(*probe) == taskbar
    assert panel.render().pixelColor(*probe) != taskbar


def test_container_is_anchored_to_the_canvas_edges(qt_app):
    """The chip frames the canvas, not the bars.

    Sized out from the bars it sat in the middle of the taskbar with a band of
    bare taskbar above and below it. Because the chip is lighter than the
    taskbar, that band read as a dark stripe rather than as empty space.
    """
    taskbar = QColor(28, 28, 28)
    presenter = BarPresenter(Metrics(), palette("semantic"), background_style="panel")
    presenter.set_background(taskbar)
    presenter.set_snapshot(make_snapshot(ConnectionState.OK))
    image = presenter.render()

    x = 60  # clear of the corner radius, clear of the percent column
    height = Metrics().height
    assert image.pixelColor(x, CONTAINER_INSET_Y - 1) == taskbar
    assert image.pixelColor(x, CONTAINER_INSET_Y) != taskbar
    assert image.pixelColor(x, height - 1 - CONTAINER_INSET_Y) != taskbar
    assert image.pixelColor(x, height - 1) == taskbar


def test_container_survives_a_canvas_too_short_to_inset(qt_app):
    """A short taskbar must get a flush chip, never one clipping the bars."""
    metrics = Metrics(height=Metrics().content_height + 2)
    presenter = BarPresenter(metrics, palette("semantic"), background_style="panel")
    presenter.set_background(QColor(28, 28, 28))
    presenter.set_snapshot(make_snapshot(ConnectionState.OK))
    image = presenter.render()
    assert image.height() == metrics.height
    assert image.pixelColor(60, metrics.top) != QColor(28, 28, 28)


def test_unknown_background_style_is_treated_as_flush(qt_app):
    presenter = BarPresenter(Metrics(), palette("semantic"), background_style="bogus")
    presenter.set_background(QColor(28, 28, 28))
    presenter.set_snapshot(make_snapshot(ConnectionState.OK))
    assert presenter.render().pixelColor(4, Metrics().top - 2) == QColor(28, 28, 28)
