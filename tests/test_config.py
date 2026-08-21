"""Config loading has to survive whatever is on disk.

It runs before any window exists, at every logon. A raised exception here is not
a visible error message - it is a bar that silently never appears.
"""

from __future__ import annotations

import json

from claude_usage_bar.config import Config


def test_defaults_are_sane():
    config = Config()
    assert config.poll_interval_sec == 60
    assert config.embed_mode == "embedded"
    assert config.notify_thresholds == [80, 95]
    assert config.background_style == "panel"


def test_notifications_are_off_by_default():
    """The bar is already glanceable; toasts were opt-in by request."""
    assert Config().notify_enabled is False


def test_hex_background_is_accepted(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"background_style": "#2B2B31"}), encoding="utf-8")
    assert Config.load(path).background_style == "#2B2B31"


def test_named_background_styles_are_accepted(tmp_path):
    for style in ("auto", "panel", "sunken"):
        path = tmp_path / f"config-{style}.json"
        path.write_text(json.dumps({"background_style": style}), encoding="utf-8")
        assert Config.load(path).background_style == style


def test_nonsense_background_falls_back(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"background_style": "rainbow"}), encoding="utf-8")
    assert Config.load(path).background_style == "panel"


def test_malformed_hex_background_falls_back(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"background_style": "#12345"}), encoding="utf-8")
    assert Config.load(path).background_style == "panel"


def test_missing_file_gives_defaults(tmp_path):
    assert Config.load(tmp_path / "nope.json").bar_width == Config().bar_width


def test_corrupt_json_falls_back_instead_of_raising(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{ this is not json", encoding="utf-8")
    assert Config.load(path).bar_width == Config().bar_width


def test_json_that_is_not_an_object_falls_back(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    assert Config.load(path).theme == "semantic"


def test_unknown_keys_from_a_newer_version_are_ignored(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"bar_width": 320, "some_future_setting": {"a": 1}}), encoding="utf-8"
    )
    assert Config.load(path).bar_width == 320


def test_out_of_range_values_are_clamped(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "poll_interval_sec": 1,
                "bar_width": 5000,
                "bar_height": 0,
                "margin": -40,
            }
        ),
        encoding="utf-8",
    )
    config = Config.load(path)
    assert config.poll_interval_sec == 15
    assert config.bar_width == 600
    assert config.bar_height == 24
    assert config.margin == 0


def test_nonsense_enum_values_fall_back(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"embed_mode": "teleport", "theme": "neon"}), encoding="utf-8"
    )
    config = Config.load(path)
    assert config.embed_mode == "embedded"
    assert config.theme == "semantic"


def test_bad_thresholds_are_repaired(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"notify_thresholds": [95, 200, 0, 80, 80]}), encoding="utf-8"
    )
    assert Config.load(path).notify_thresholds == [80, 95]


def test_empty_thresholds_get_the_defaults_back(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"notify_thresholds": []}), encoding="utf-8")
    assert Config.load(path).notify_thresholds == [80, 95]


def test_wrong_type_does_not_crash_startup(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"poll_interval_sec": "sixty"}), encoding="utf-8")
    assert Config.load(path).poll_interval_sec == Config().poll_interval_sec


def test_round_trip(tmp_path):
    path = tmp_path / "config.json"
    original = Config(bar_width=320, theme="claude", hidden=True)
    original.save(path)

    loaded = Config.load(path)
    assert loaded.bar_width == 320
    assert loaded.theme == "claude"
    assert loaded.hidden is True
