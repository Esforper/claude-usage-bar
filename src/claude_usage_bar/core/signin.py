"""Adds an account by signing in to Claude Code in a scratch folder.

`claude /login` in a terminal replaces the session Claude Code is using, and
the session it replaces is lost unless the bar happened to save its newest
tokens first. This sign-in never touches that session: it runs
`claude auth login` with `CLAUDE_CONFIG_DIR` pointing at a scratch folder,
reads back what Claude Code stored there, and deletes the folder.

Facts this relies on, as documented by realiti4/claude-swap (`signin.py`, MIT,
read from Claude Code 2.1.332):

* The config (`.claude.json`) and the credential file follow `CLAUDE_CONFIG_DIR`.
* `claude auth login` does not revoke the sign-in it replaces; `claude auth
  logout` and `/logout` do. So the scratch folder is deleted, never logged out.
* The sign-in's cleanup also deletes a credential in the Anthropic profile
  store, so `ANTHROPIC_CONFIG_DIR` is pointed into the scratch folder too.
* Some variables would bypass or redirect the sign-in and are removed:
  `CLAUDE_CODE_FORCE_WINDOWS_CREDMAN` would store it in Credential Manager.
* A browser that already has a claude.ai session completes the sign-in as that
  account without asking. `BROWSER=true` stops Claude Code from opening one, so
  the user opens the printed link where the right account can sign in.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .claude_config import ACCOUNT_KEY
from .credentials import OAUTH_KEY, CredentialsError

SCRATCH_DIR_NAME = "signin"
CREATE_NEW_CONSOLE = 0x00000010

DROPPED_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR",
    "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR",
    "CLAUDE_SECURESTORAGE_CONFIG_DIR",
    "CLAUDE_CODE_OAUTH_REFRESH_TOKEN",
    "CLAUDE_CODE_OAUTH_SCOPES",
    "CLAUDE_CODE_FORCE_WINDOWS_CREDMAN",
)


@dataclass(frozen=True)
class SignIn:
    """What Claude Code stored for one completed sign-in."""

    oauth: dict  # claudeAiOauth, exactly as Claude Code wrote it
    account: dict  # oauthAccount from the scratch .claude.json

    @property
    def account_id(self) -> str:
        return str(self.account.get("accountUuid") or "")

    @property
    def email(self) -> str:
        return str(self.account.get("emailAddress") or "")


def scratch_dir(state_dir: Path) -> Path:
    return state_dir / SCRATCH_DIR_NAME


def sign_in_env(scratch: Path, base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(base if base is not None else os.environ)
    for name in DROPPED_ENV:
        env.pop(name, None)
    env["CLAUDE_CONFIG_DIR"] = str(scratch)
    env["ANTHROPIC_CONFIG_DIR"] = str(scratch / "anthropic")
    env["BROWSER"] = "true"
    return env


def find_claude() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "claude.exe"
    return str(fallback) if fallback.is_file() else None


def remove_scratch(scratch: Path) -> None:
    shutil.rmtree(scratch, ignore_errors=True)


def start(state_dir: Path) -> subprocess.Popen:
    """Open `claude auth login` in its own console window. Raises CredentialsError."""
    claude = find_claude()
    if claude is None:
        raise CredentialsError("Claude Code (`claude`) was not found on PATH")
    scratch = scratch_dir(state_dir)
    remove_scratch(scratch)  # whatever an earlier, interrupted sign-in left
    if scratch.exists():
        raise CredentialsError(f"could not clear {scratch}")
    scratch.mkdir(parents=True)
    try:
        return subprocess.Popen(
            [claude, "auth", "login"],
            env=sign_in_env(scratch),
            cwd=scratch,
            creationflags=CREATE_NEW_CONSOLE,
        )
    except OSError as exc:
        remove_scratch(scratch)
        raise CredentialsError(f"could not start Claude Code: {exc}") from exc


def read_result(scratch: Path) -> SignIn:
    """What the finished sign-in stored. Raises CredentialsError."""
    try:
        config = json.loads((scratch / ".claude.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = None
    account = config.get(ACCOUNT_KEY) if isinstance(config, dict) else None
    if not isinstance(account, dict) or not account.get("accountUuid"):
        raise CredentialsError("the sign-in did not finish - nothing was added")
    try:
        raw = json.loads((scratch / ".credentials.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    oauth = raw.get(OAUTH_KEY) if isinstance(raw, dict) else None
    if not isinstance(oauth, dict) or not oauth.get("accessToken") or not oauth.get(
        "refreshToken"
    ):
        raise CredentialsError(
            "the sign-in stored no Claude subscription login - nothing was added"
        )
    return SignIn(oauth=oauth, account=account)
