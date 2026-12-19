"""Switches the Claude desktop app between accounts by swapping its data folder.

The desktop app keeps one signed-in account, and everything that makes up that
sign-in (cookies, local storage, settings, local Claude Code and Cowork
sessions) lives in one data folder. Each account gets a parked copy of that
folder; a switch closes Claude, moves the current account's items out to its
parking folder, moves the target's items in, and starts Claude again. Chats
live online and are not touched.

The method, and the details that make it safe, follow
blackrowan-studio/claude-account-switcher (MIT):

* `vm_bundles` (the Cowork VM image) is the same for every account and stays;
  Windows' Cowork VM service keeps it open even with Claude closed. The MCP
  setup (`SHARED_ITEMS`) stays as well, so every account has the same servers.
  A parked copy of a shared item, left from before it was shared, is kept in
  its parking folder and never moved in.
* Browser caches are deleted, never moved: Claude rebuilds them, and they are
  the files a closing helper process is most likely to still hold.
* Every move is a rename on the same volume, recorded in a journal. If one
  fails, the moves made so far are undone in reverse order. The journal is
  also written to disk, so a switch cut short by a crash is undone at the next
  start (`recover`).
* A marker file in the data folder and in each parking folder names the
  account it holds.
* Never use "Log out" inside Claude: that revokes the open account's session.

The first switch to an account that has no parked copy opens Claude signed
out; sign in once and the account is kept from then on.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

MARKER_NAME = ".claudebar-desktop-account"
JOURNAL_NAME = "desktop-swap-journal.json"
PARK_DIR_NAME = "desktop-accounts"

#: Same for every account; stays in the data folder. Besides the Cowork VM
#: image, the MCP setup: `claude_desktop_config.json` (MCP servers) and the
#: desktop extensions with their settings, so every account has the same tools.
SHARED_ITEMS = frozenset(
    {
        "vm_bundles",
        "claude_desktop_config.json",
        "Claude Extensions",
        "Claude Extensions Settings",
        "extensions-installations.json",
        "extensions-blocklist.json",
    }
)
#: Throwaway browser caches: deleted on a switch, never moved.
CACHE_ITEMS = frozenset(
    {
        "Cache",
        "Code Cache",
        "GPUCache",
        "DawnCache",
        "DawnGraphiteCache",
        "DawnWebGPUCache",
        "GrShaderCache",
        "ShaderCache",
        "GPUPersistentCache",
    }
)
#: Files a real data folder always has; a parking folder without them is refused.
REQUIRED_ITEMS = ("Local State",)


class SwapError(Exception):
    pass


@dataclass(frozen=True)
class Move:
    src: Path
    dst: Path


def _safe_name(account_id: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in account_id)


def park_dir(state_dir: Path, account_id: str) -> Path:
    return state_dir / PARK_DIR_NAME / _safe_name(account_id)


def data_dir_candidates(family: str | None) -> list[Path]:
    """Where the desktop app keeps its data, newest layout first."""
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    roaming = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    candidates: list[Path] = []
    if family:
        candidates.append(local / "Claude-Data" / family.lower())
        candidates.append(local / "Packages" / family / "LocalCache" / "Roaming" / "Claude")
    candidates.append(roaming / "Claude")
    return candidates


def find_data_dir(candidates: list[Path]) -> Path | None:
    """The first candidate in use: it exists, holds `Local State`, and is not a
    stub the app left behind after moving its data (`.user-data-left.*`)."""
    for path in candidates:
        if not (path / "Local State").is_file():
            continue
        if any(path.glob(".user-data-left.*")):
            continue
        return path
    return None


def current_account(data_dir: Path) -> str | None:
    try:
        return (data_dir / MARKER_NAME).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def set_current_account(data_dir: Path, account_id: str) -> None:
    (data_dir / MARKER_NAME).write_text(account_id, encoding="utf-8")


def parked_accounts(state_dir: Path) -> set[str]:
    root = state_dir / PARK_DIR_NAME
    found: set[str] = set()
    if not root.is_dir():
        return found
    for folder in root.iterdir():
        name = current_account(folder)
        if name and has_data(folder):
            found.add(name)
    return found


def has_data(folder: Path) -> bool:
    return all((folder / item).exists() for item in REQUIRED_ITEMS)


def _swap_items(folder: Path) -> list[Path]:
    keep = SHARED_ITEMS | CACHE_ITEMS | {MARKER_NAME}
    try:
        return sorted(p for p in folder.iterdir() if p.name not in keep)
    except FileNotFoundError:
        return []


def _shared_leftovers(folder: Path) -> list[Path]:
    return [p for p in folder.iterdir() if p.name in SHARED_ITEMS]


def remove_caches(folder: Path) -> None:
    for name in CACHE_ITEMS:
        path = folder / name
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)


def _write_journal(state_dir: Path, moves: list[Move]) -> None:
    path = state_dir / JOURNAL_NAME
    data = [{"src": str(m.src), "dst": str(m.dst)} for m in moves]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _clear_journal(state_dir: Path) -> None:
    (state_dir / JOURNAL_NAME).unlink(missing_ok=True)


def _undo(moves: list[Move]) -> list[Path]:
    """Move everything back, newest first. Returns what could not be moved."""
    failed: list[Path] = []
    for move in reversed(moves):
        try:
            os.rename(move.dst, move.src)
        except OSError as exc:
            log.error("could not move %s back: %s", move.dst, exc)
            failed.append(move.dst)
    return failed


def _move_all(items: list[Path], dest: Path, moves: list[Move], state_dir: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for item in items:
        target = dest / item.name
        if target.exists():
            raise SwapError(f"{target} is in the way")
        # os.rename never copies: a move to another volume fails instead.
        os.rename(item, target)
        moves.append(Move(item, target))
        _write_journal(state_dir, moves)


def recover(state_dir: Path) -> bool:
    """Undo a switch that a crash cut short. Returns True if one was found."""
    path = state_dir / JOURNAL_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, json.JSONDecodeError) as exc:
        log.error("unreadable desktop switch journal %s: %s", path, exc)
        return False
    moves = [Move(Path(m["src"]), Path(m["dst"])) for m in data]
    pending = [m for m in moves if m.dst.exists() and not m.src.exists()]
    failed = _undo(pending)
    if failed:
        log.error("desktop switch recovery left %d item(s) parked", len(failed))
        return True
    _clear_journal(state_dir)
    log.warning("undid %d move(s) of an unfinished desktop switch", len(pending))
    return True


def swap(state_dir: Path, data_dir: Path, current: str, target: str) -> None:
    """Park `current`'s items and bring `target`'s in. Claude must be closed.

    Raises SwapError with nothing changed, or after undoing every move.
    """
    if current == target:
        return
    out_park = park_dir(state_dir, current)
    in_park = park_dir(state_dir, target)
    if _swap_items(out_park):
        raise SwapError(f"{out_park} already holds files - nothing was changed")
    if in_park.exists() and _swap_items(in_park) and not has_data(in_park):
        raise SwapError(f"{in_park} does not look like Claude data - nothing was changed")

    remove_caches(data_dir)
    if in_park.exists():
        remove_caches(in_park)
    outgoing = _swap_items(data_dir)
    incoming = _swap_items(in_park)

    moves: list[Move] = []
    try:
        _move_all(outgoing, out_park, moves, state_dir)
        set_current_account(out_park, current)
        _move_all(incoming, data_dir, moves, state_dir)
        set_current_account(data_dir, target)
    except (OSError, SwapError) as exc:
        failed = _undo(moves)
        set_current_account(data_dir, current)
        (out_park / MARKER_NAME).unlink(missing_ok=True)
        if failed:
            raise SwapError(
                f"switch failed and {len(failed)} item(s) could not be moved back "
                f"from {out_park}: {exc}"
            ) from exc
        _clear_journal(state_dir)
        raise SwapError(f"switch failed and was undone: {exc}") from exc

    _clear_journal(state_dir)
    if in_park.exists() and not _swap_items(in_park) and not _shared_leftovers(in_park):
        shutil.rmtree(in_park, ignore_errors=True)  # only its marker and caches are left
    log.info("Claude desktop data switched from %s to %s", current, target)
