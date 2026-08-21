"""Language switching.

English is the source language, so the interesting failure is not "Turkish is
wrong" but "a string was never routed through `t()` at all" - it then stays
English in Turkish, silently.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from claude_usage_bar import i18n
from claude_usage_bar.config import Config
from claude_usage_bar.core.models import humanize_age, humanize_delta


@pytest.fixture(autouse=True)
def reset_language():
    """Language is process-global; never let a test leak into the next one."""
    yield
    i18n.set_language(i18n.DEFAULT_LANGUAGE)


def test_english_is_the_default():
    assert i18n.language() == "en"
    assert Config().language == "en"


def test_unknown_language_falls_back_to_english():
    assert i18n.set_language("klingon") == "en"
    assert Config(language="klingon").clamp().language == "en"


def test_untranslated_string_stays_readable_english():
    i18n.set_language("tr")
    assert i18n.t("Something nobody translated") == "Something nobody translated"


def test_turkish_catalogue_is_applied():
    assert i18n.t("Refresh now") == "Refresh now"
    i18n.set_language("tr")
    assert i18n.t("Refresh now") == "Şimdi yenile"


def test_placeholders_survive_translation():
    i18n.set_language("tr")
    assert i18n.t("updated {age}", age="2 sa önce") == "güncellendi: 2 sa önce"


def test_percent_sign_swaps_sides():
    assert i18n.percent(42) == "42%"
    i18n.set_language("tr")
    assert i18n.percent(42) == "%42"


def test_durations_follow_the_language():
    assert humanize_delta(timedelta(days=3, hours=8)) == "3d 8h"
    assert humanize_age(timedelta(seconds=12)) == "12s ago"
    i18n.set_language("tr")
    assert humanize_delta(timedelta(days=3, hours=8)) == "3g 8s"
    assert humanize_age(timedelta(seconds=12)) == "12 sn önce"


def test_every_turkish_entry_has_placeholders_matching_its_source():
    """A catalogue entry that drops a placeholder would blow up at render time.

    `t()` catches that and falls back, but a missing value in the UI is still a
    bug; catching it here means it never ships.
    """
    import re

    fields = lambda s: set(re.findall(r"\{(\w+)\}", s))  # noqa: E731
    for source, translation in i18n._TURKISH.items():
        assert fields(source) == fields(translation), source


def test_tray_menu_rebuilds_in_the_new_language(qt_app):
    from claude_usage_bar.ui.theme import palette
    from claude_usage_bar.ui.tray import TrayIcon

    tray = TrayIcon(palette("semantic"), embed_mode="embedded", bar_width=240, autostart=False)
    labels = lambda: [a.text() for a in tray.menu.actions()]  # noqa: E731
    assert "Refresh now" in labels()

    i18n.set_language("tr")
    tray.retranslate()
    assert "Şimdi yenile" in labels()
    # The mode is carried as data, so a translated menu still round-trips.
    tray.set_mode("floating")
    checked = [a.data() for a in tray._mode_group.actions() if a.isChecked()]
    assert checked == ["floating"]
