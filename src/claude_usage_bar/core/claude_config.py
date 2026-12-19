"""Claude Code's own files around a sign-in, and its own locks on them.

A sign-in lives in two places, and a switch must change both:

* `.credentials.json` holds the tokens (`claudeAiOauth`).
* The global config (`~/.claude.json`) holds `oauthAccount`: which account
  Claude Code believes it is signed in as. Left alone, Claude Code keeps
  naming the old account and can refuse a session as belonging to another one.

Claude Code guards both files with the npm `proper-lockfile` scheme: the lock
is a directory, `mkdir` is the mutex, and a holder touches it every 5 s. The
token refresh takes `<config-home>/.oauth_refresh.lock` and then the legacy
`<config-home>.lock` (stale after 60 s); config writes take
`<config file>.lock` (stale after 10 s). Holding the same locks while switching
stops a running Claude Code from saving a renewed old-account token over the
one just written. This protocol is documented, from the Claude Code 2.1.218
bundle, in realiti4/claude-swap (`claude_locks.py`, MIT), whose switch also
rewrites `oauthAccount`.
"""

from __future__ import annotations

import json
import os
import stat
import time
from collections.abc import Generator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from .credentials import CredentialsError

ACCOUNT_KEY = "oauthAccount"

CREDENTIALS_STALE_S = 60.0
CONFIG_STALE_S = 10.0
LOCK_TIMEOUT_S = 9.0
_POLL_S = 0.1


class ClaudeBusy(CredentialsError):
    """Claude Code held its lock for longer than we are willing to wait."""


def global_config_path(config_home: Path) -> Path:
    """The global config Claude Code uses for `config_home` (the folder that
    holds `.credentials.json`): the legacy `.config.json` inside it when that is
    a non-empty file, else `.claude.json` beside it (default home) or inside it
    (`CLAUDE_CONFIG_DIR`)."""
    legacy = config_home / ".config.json"
    try:
        st = legacy.stat()
        if stat.S_ISREG(st.st_mode) and st.st_size > 0:
            return legacy
    except OSError:
        pass
    if config_home == Path.home() / ".claude":
        return Path.home() / ".claude.json"
    return config_home / ".claude.json"


@contextmanager
def _lock_dir(path: Path, stale_s: float, timeout_s: float) -> Generator[None]:
    deadline = time.monotonic() + timeout_s
    path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            os.mkdir(path)
            break
        except FileExistsError:
            try:
                if time.time() - os.stat(path).st_mtime > stale_s:
                    os.rmdir(path)  # its holder died; take it over
                    continue
            except OSError:
                continue  # released or taken over meanwhile: try again
            if time.monotonic() >= deadline:
                raise ClaudeBusy(
                    "Claude Code is updating its sign-in right now - try again"
                ) from None
            time.sleep(_POLL_S)
    try:
        yield
    finally:
        with suppress(OSError):
            os.rmdir(path)


@contextmanager
def claude_locks(
    config_home: Path, config_path: Path, *, timeout_s: float = LOCK_TIMEOUT_S
) -> Generator[None]:
    """Hold Claude Code's two credential locks, then its config lock."""
    with ExitStack() as stack:
        stack.enter_context(
            _lock_dir(config_home / ".oauth_refresh.lock", CREDENTIALS_STALE_S, timeout_s)
        )
        stack.enter_context(
            _lock_dir(
                config_home.parent / (config_home.name + ".lock"),
                CREDENTIALS_STALE_S,
                timeout_s,
            )
        )
        stack.enter_context(
            _lock_dir(
                config_path.parent / (config_path.name + ".lock"), CONFIG_STALE_S, timeout_s
            )
        )
        yield


def read_config(path: Path) -> dict | None:
    """The global config, {} if it does not exist. Raises CredentialsError if it
    exists but cannot be read - it must then not be rewritten."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise CredentialsError(f"could not read {path.name}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CredentialsError(f"{path.name} is not valid JSON") from exc
    if not isinstance(data, dict):
        raise CredentialsError(f"{path.name} is not a JSON object")
    return data


def read_account(path: Path) -> dict | None:
    """`oauthAccount` from the global config, or None."""
    try:
        data = read_config(path)
    except CredentialsError:
        return None
    account = (data or {}).get(ACCOUNT_KEY)
    return account if isinstance(account, dict) else None


def write_config(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".claudebar.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)  # atomic on NTFS
