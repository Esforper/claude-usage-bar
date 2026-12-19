"""Tests for switching the Claude desktop app by swapping its data folder, and
for telling the Claude Code it runs apart from terminal sessions."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from claude_usage_bar.platform_win import desktop_app, desktop_swap, processes
from claude_usage_bar.platform_win.desktop_swap import MARKER_NAME


def make_profile(folder: Path, who: str) -> None:
    """A fake Claude data folder signed in as `who`."""
    (folder / "Local Storage").mkdir(parents=True)
    (folder / "Local Storage" / "leveldb").write_text(who, encoding="utf-8")
    (folder / "Local State").write_text(json.dumps({"who": who}), encoding="utf-8")
    (folder / "Cache").mkdir()
    (folder / "Cache" / "junk").write_text("x", encoding="utf-8")
    (folder / "vm_bundles").mkdir()
    (folder / "vm_bundles" / "rootfs.vhdx").write_text("vm", encoding="utf-8")


def who(folder: Path) -> str:
    return json.loads((folder / "Local State").read_text(encoding="utf-8"))["who"]


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "Roaming" / "Claude"
    make_profile(data, "a")
    desktop_swap.set_current_account(data, "uuid-a")
    return tmp_path / "state", data


def test_first_switch_parks_the_current_account(env):
    state, data = env
    desktop_swap.swap(state, data, "uuid-a", "uuid-b")

    park = desktop_swap.park_dir(state, "uuid-a")
    assert who(park) == "a"
    assert desktop_swap.current_account(park) == "uuid-a"
    assert desktop_swap.current_account(data) == "uuid-b"
    assert not (data / "Local State").exists()  # Claude opens signed out
    assert (data / "vm_bundles" / "rootfs.vhdx").exists()  # shared, stays
    assert not (data / "Cache").exists() and not (park / "Cache").exists()
    assert desktop_swap.parked_accounts(state) == {"uuid-a"}


def test_switching_back_and_forth_keeps_both_accounts(env):
    state, data = env
    desktop_swap.swap(state, data, "uuid-a", "uuid-b")
    make_profile_items = data / "Local State"
    make_profile_items.write_text(json.dumps({"who": "b"}), encoding="utf-8")

    desktop_swap.swap(state, data, "uuid-b", "uuid-a")
    assert who(data) == "a"
    assert (data / "Local Storage" / "leveldb").read_text(encoding="utf-8") == "a"
    assert who(desktop_swap.park_dir(state, "uuid-b")) == "b"
    assert not desktop_swap.park_dir(state, "uuid-a").exists()

    desktop_swap.swap(state, data, "uuid-a", "uuid-b")
    assert who(data) == "b"
    assert desktop_swap.parked_accounts(state) == {"uuid-a"}
    assert not (state / desktop_swap.JOURNAL_NAME).exists()


def test_a_failed_move_is_undone(env, monkeypatch):
    state, data = env
    real_rename = os.rename
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise PermissionError("file in use")
        return real_rename(src, dst)

    monkeypatch.setattr(desktop_swap.os, "rename", flaky)
    with pytest.raises(desktop_swap.SwapError, match="undone"):
        desktop_swap.swap(state, data, "uuid-a", "uuid-b")

    assert who(data) == "a"
    assert (data / "Local Storage" / "leveldb").exists()
    assert desktop_swap.current_account(data) == "uuid-a"
    assert desktop_swap.parked_accounts(state) == set()
    assert not (state / desktop_swap.JOURNAL_NAME).exists()


def test_a_crash_mid_switch_is_undone_at_start(env, monkeypatch):
    state, data = env
    real_rename = os.rename
    calls = {"n": 0}

    class Crash(BaseException):
        pass

    def crashing(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise Crash
        return real_rename(src, dst)

    monkeypatch.setattr(desktop_swap.os, "rename", crashing)
    with pytest.raises(Crash):
        desktop_swap.swap(state, data, "uuid-a", "uuid-b")
    monkeypatch.setattr(desktop_swap.os, "rename", real_rename)
    assert (state / desktop_swap.JOURNAL_NAME).exists()

    assert desktop_swap.recover(state)
    assert who(data) == "a" and (data / "Local Storage" / "leveldb").exists()
    assert not (state / desktop_swap.JOURNAL_NAME).exists()
    assert not desktop_swap.recover(state)


def test_a_busy_parking_folder_stops_before_any_move(env):
    state, data = env
    park = desktop_swap.park_dir(state, "uuid-a")
    park.mkdir(parents=True)
    (park / "stray").write_text("x", encoding="utf-8")
    with pytest.raises(desktop_swap.SwapError, match="nothing was changed"):
        desktop_swap.swap(state, data, "uuid-a", "uuid-b")
    assert who(data) == "a"


def test_find_data_dir_skips_missing_and_moved_folders(tmp_path):
    new, packaged, classic = tmp_path / "new", tmp_path / "pkg", tmp_path / "classic"
    make_profile(packaged, "x")
    (packaged / ".user-data-left.2026").write_text("", encoding="utf-8")
    make_profile(classic, "y")
    assert desktop_swap.find_data_dir([new, packaged, classic]) == classic


def test_msix_launch_goes_through_the_package():
    install = desktop_app.Install(Path("C:/x/Claude.exe"), "Claude_abc", "Claude")
    assert install.launch_args() == ["explorer.exe", "shell:AppsFolder\\Claude_abc!Claude"]
    classic = desktop_app.Install(Path("C:/x/claude.exe"), None, None)
    assert classic.launch_args() == [str(Path("C:/x/claude.exe"))]


def test_app_pids_are_the_app_and_its_own_claude_code(monkeypatch, tmp_path):
    data = tmp_path / "Claude"
    monkeypatch.setattr(
        processes,
        "claude_processes",
        lambda: [
            (1, r"C:\Program Files\WindowsApps\Claude_1.0_x64__abc\app\Claude.exe"),
            (2, str(data / "claude-code" / "2.1.0" / "claude.exe")),
            (3, r"C:\Users\u\.local\bin\claude.exe"),
            (4, None),
        ],
    )
    assert desktop_app.app_pids(data) == [1, 2]
    assert desktop_app.code_session_pids(data) == [2]


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\u\AppData\Roaming\Claude\claude-code\2.1.0\claude.exe",
        r"C:\Users\u\AppData\Local\Claude-Data\claude_abc\claude-code\2.1.0\claude.exe",
    ],
)
def test_desktop_sessions_are_not_terminal_sessions(path: str) -> None:
    assert processes.is_desktop_session(path)


def test_terminal_claude_is_not_a_desktop_session() -> None:
    assert not processes.is_desktop_session(r"C:\Users\u\.local\bin\claude.exe")


def test_marker_is_not_swapped(env):
    state, data = env
    desktop_swap.swap(state, data, "uuid-a", "uuid-b")
    assert (data / MARKER_NAME).read_text(encoding="utf-8") == "uuid-b"


def test_mcp_setup_is_shared_by_every_account(env):
    state, data = env
    (data / "claude_desktop_config.json").write_text('{"mcpServers": {"x": {}}}', "utf-8")
    (data / "Claude Extensions").mkdir()
    desktop_swap.swap(state, data, "uuid-a", "uuid-b")
    assert (data / "claude_desktop_config.json").exists()
    assert (data / "Claude Extensions").is_dir()
    park = desktop_swap.park_dir(state, "uuid-a")
    assert not (park / "claude_desktop_config.json").exists()


def test_an_old_parked_mcp_config_is_kept_but_not_moved_in(env):
    state, data = env
    (data / "claude_desktop_config.json").write_text("shared", "utf-8")
    desktop_swap.swap(state, data, "uuid-a", "uuid-b")
    old = desktop_swap.park_dir(state, "uuid-a") / "claude_desktop_config.json"
    old.write_text("old per-account copy", "utf-8")

    desktop_swap.swap(state, data, "uuid-b", "uuid-a")
    assert (data / "claude_desktop_config.json").read_text("utf-8") == "shared"
    assert old.read_text("utf-8") == "old per-account copy"
    assert who(data) == "a"
