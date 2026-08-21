"""Vertical and horizontal placement inside the taskbar.

Measured on Windows 11 (48px taskbar): the shell's tallest element is the
two-line clock at y+12..y+35, and the tray glyphs sit inside that. The bars stay
inside that band - an earlier build was 26px tall and read as overflowing the
taskbar even though it was centred - while the percent column, which needs more
height than a bar does, fills the band out.
"""

from __future__ import annotations

from dataclasses import replace

from claude_usage_bar.platform_win._win import ABE_BOTTOM, ABE_LEFT
from claude_usage_bar.platform_win.taskbar import TaskbarInfo, compute_slot
from claude_usage_bar.ui.theme import CONTAINER_PAD_X, Metrics, container_inset

#: Where the shell's own clock sits, relative to the top of a 48px taskbar.
SHELL_CONTENT_TOP = 12
SHELL_CONTENT_BOTTOM = 36  # exclusive


def test_content_block_stays_inside_the_shell_clock_band():
    metrics = Metrics()
    assert metrics.top >= SHELL_CONTENT_TOP
    assert metrics.top + metrics.content_height <= SHELL_CONTENT_BOTTOM


def test_bars_are_stacked_without_overlap():
    metrics = Metrics()
    weekly_bottom = metrics.weekly_y + metrics.weekly_height
    assert weekly_bottom <= metrics.main_y
    assert metrics.main_y - weekly_bottom == metrics.gap


def test_five_hour_bar_stays_the_dominant_one():
    """The 5-hour window is the headline; the weekly stripe must stay secondary.

    Twice the stripe, not four times it: at 16px the 5-hour bar painted a wide
    empty slab at a low reading and the stripe above it looked detached.
    """
    metrics = Metrics()
    assert 2 * metrics.weekly_height <= metrics.main_height <= 3 * metrics.weekly_height


def test_block_is_vertically_centred():
    metrics = Metrics()
    above = metrics.top
    below = metrics.height - (metrics.top + metrics.content_height)
    assert abs(above - below) <= 1


def test_track_leaves_room_for_the_percent_text():
    metrics = Metrics()
    assert metrics.track_width() + metrics.text_gap + metrics.text_width == metrics.width


def test_narrow_bar_keeps_a_usable_track():
    assert Metrics(width=160).track_width() >= 100


def test_flush_bar_uses_the_whole_widget_width():
    """Nothing is drawn behind the bars, so there is no edge to clear."""
    assert container_inset("auto") == 0
    assert container_inset("bogus") == 0


def test_container_styles_pull_the_content_off_the_chip_edges():
    """Every style that paints a chip must also reserve room inside it.

    Without this the bars touch the chip's round caps and the corner radius
    clips the weekly percentage, which is what made the widget look broken.
    """
    for style in ("panel", "sunken", "#202024"):
        assert container_inset(style) == CONTAINER_PAD_X


def test_percent_column_fits_inside_a_container():
    metrics = Metrics()
    span = metrics.width - container_inset("panel") * 2
    track = metrics.track_width(span)
    assert track + metrics.text_gap + metrics.text_width == span


def test_shorter_taskbar_still_centres_the_block():
    """Small-icon and scaled taskbars are shorter; the block must not clip."""
    for height in (32, 40, 48, 56):
        metrics = Metrics(height=height)
        assert metrics.top >= 0
        assert metrics.top + metrics.content_height <= height


# --------------------------------------------------------------- taskbar slot


def _taskbar(height: int = 48, dpi: int = 96, screen_width: int = 1920) -> TaskbarInfo:
    """A bottom-edge taskbar shaped like the one in the module docstring."""
    bottom = 1080
    return TaskbarInfo(
        hwnd=1,
        left=0,
        top=bottom - height,
        right=screen_width,
        bottom=bottom,
        edge=ABE_BOTTOM,
        tray_notify_left=1687,
        task_list_right=455,
        dpi=dpi,
    )


def test_slot_never_covers_the_taskbar_edges():
    """The shell paints a 1px separator along the taskbar's top edge.

    The canvas is opaque - it blits every pixel it owns - so a slot as tall as
    the taskbar lands its first row on that separator and wipes it out for the
    width of the bar. Measured on the live taskbar before this was fixed: the
    line was missing between x=29 and x=268 with a 240px bar.
    """
    info = _taskbar()
    slot = compute_slot(info, bar_width=240, bar_height=48, margin=12)
    assert slot is not None
    assert slot.screen_y > info.top
    assert slot.screen_y + slot.height < info.bottom


def test_slot_keeps_the_edges_clear_on_a_short_taskbar():
    """Asking for more height than there is must shrink, not overflow."""
    info = _taskbar(height=32)
    slot = compute_slot(info, bar_width=240, bar_height=48, margin=12)
    assert slot is not None
    assert slot.screen_y > info.top
    assert slot.screen_y + slot.height < info.bottom


def test_slot_scales_the_edge_inset_with_dpi():
    info = _taskbar(height=72, dpi=144)  # 150%
    slot = compute_slot(info, bar_width=360, bar_height=72, margin=18)
    assert slot is not None
    assert slot.screen_y - info.top >= 3
    assert info.bottom - (slot.screen_y + slot.height) >= 3


def test_slot_stays_clear_of_the_notification_area():
    info = _taskbar()
    slot = compute_slot(info, bar_width=240, bar_height=48, margin=12)
    assert slot is not None
    assert slot.screen_x + slot.width == info.tray_notify_left - 12


def test_vertical_taskbar_has_no_slot():
    """A wide horizontal bar has nowhere to go; the caller falls back to floating."""
    info = _taskbar()
    sideways = replace(info, edge=ABE_LEFT)
    assert compute_slot(sideways, bar_width=240, bar_height=48, margin=12) is None
