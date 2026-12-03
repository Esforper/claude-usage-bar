"""Several Claude accounts, one of them active for Claude Code.

Claude Code keeps exactly one session in `.credentials.json`. Every account the
user ever signs in with there is copied into `accounts/<id>.json`, in the same
shape (`claudeAiOauth` plus our own `account` block), so it can still be shown
and renewed after a `claude /login` has replaced it.

Who renews which token is the whole safety story, as in `credentials.py`:

* The ACTIVE account's copy is only a mirror. Its live token is the one in
  `.credentials.json`, renewed by Claude Code or the main store - never through
  the mirror, or the two copies would rotate the refresh token out from under
  each other.
* Every OTHER account exists only in its copy, so the bar is its sole owner and
  renews it without asking anyone.

Making an account active swaps the two roles: the outgoing account's freshest
tokens are saved first, then the chosen account's tokens are written into
`.credentials.json`, every other key in that file left as it was.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .credentials import (
    OAUTH_KEY,
    Credentials,
    CredentialsError,
    CredentialStore,
    _FileLock,
)

log = logging.getLogger(__name__)

PROFILE_URL = "https://api.anthropic.com/api/oauth/profile"
META_KEY = "account"


@dataclass(frozen=True)
class Account:
    id: str
    email: str
    plan: str | None
    path: Path


def fetch_profile(access_token: str, *, timeout: float = 15.0) -> dict:
    """Who a token belongs to: {"id", "email"}. Raises CredentialsError."""
    request = urllib.request.Request(
        PROFILE_URL,
        headers={
            "Authorization": f"Bearer {access_token}",
            "anthropic-beta": "oauth-2025-04-20",
            "Accept": "application/json",
            "User-Agent": "claude-usage-bar/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise CredentialsError(f"could not read the account profile: {exc}") from exc
    account = data.get("account") or {}
    email = account.get("email") or account.get("email_address")
    account_id = account.get("uuid") or email
    if not account_id or not email:
        raise CredentialsError("the profile response names no account")
    return {"id": str(account_id), "email": str(email)}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)  # atomic on NTFS


def _safe_name(account_id: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in account_id)


class AccountStore:
    """The saved accounts, and which of them Claude Code is signed in with."""

    def __init__(self, root: Path, main_store: CredentialStore) -> None:
        self.root = root
        self.main_store = main_store
        self.active_id: str | None = None
        self._stores: dict[str, CredentialStore] = {}

    # ---------------------------------------------------------------- reading

    def list(self) -> list[Account]:
        accounts: list[Account] = []
        for path in sorted(self.root.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            meta = raw.get(META_KEY) or {}
            oauth = raw.get(OAUTH_KEY) or {}
            if not meta.get("id") or not oauth.get("accessToken"):
                continue
            plan = Credentials.from_oauth_dict(oauth, path).plan_label
            accounts.append(Account(meta["id"], meta.get("email") or meta["id"], plan, path))
        return accounts

    def get(self, account_id: str) -> Account | None:
        return next((a for a in self.list() if a.id == account_id), None)

    def store_for(self, account_id: str | None) -> CredentialStore:
        """The store that may renew this account's token (see module docstring)."""
        if not account_id or account_id == self.active_id:
            return self.main_store
        account = self.get(account_id)
        if account is None:
            return self.main_store
        store = self._stores.get(account_id)
        if store is None or store.paths != [account.path]:
            store = CredentialStore(
                state_dir=self.root / "_state" / _safe_name(account_id),
                paths=[account.path],
                read_only=self.main_store.read_only,
            )
            self._stores[account_id] = store
        store.read_only = self.main_store.read_only
        return store

    # ---------------------------------------------------------------- syncing

    def _active_oauth(self) -> tuple[dict, dict, Path] | None:
        path = self.main_store.resolved_path()
        if path is None:
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        oauth = raw.get(OAUTH_KEY)
        if not isinstance(oauth, dict) or not oauth.get("accessToken"):
            return None
        return raw, oauth, path

    def _match(self, oauth: dict) -> Account | None:
        for account in self.list():
            try:
                saved = json.loads(account.path.read_text(encoding="utf-8"))[OAUTH_KEY]
            except (OSError, json.JSONDecodeError, KeyError):
                continue
            if saved.get("accessToken") == oauth.get("accessToken") or (
                oauth.get("refreshToken")
                and saved.get("refreshToken") == oauth.get("refreshToken")
            ):
                return account
        return None

    def sync_active(self) -> str | None:
        """Mirror Claude Code's current session into its saved copy.

        A session we have not seen before - a fresh `claude /login` - is looked
        up once and saved as a new account. Returns the active account's id.
        """
        found = self._active_oauth()
        if found is None:
            self.active_id = None
            return None
        _raw, oauth, _path = found

        account = self._match(oauth)
        if account is None:
            try:
                profile = fetch_profile(oauth["accessToken"])
            except CredentialsError as exc:
                log.info("active session not identified yet: %s", exc)
                return self.active_id
            path = self.root / f"{_safe_name(profile['id'])}.json"
            log.info("saving Claude account %s", profile["email"])
            _write_json(path, {OAUTH_KEY: oauth, META_KEY: profile})
            self.active_id = profile["id"]
            return self.active_id

        saved = json.loads(account.path.read_text(encoding="utf-8"))
        if saved.get(OAUTH_KEY) != oauth:
            saved[OAUTH_KEY] = oauth
            _write_json(account.path, saved)
        self.active_id = account.id
        return account.id

    # -------------------------------------------------------------- switching

    def make_active(self, account_id: str) -> None:
        """Sign Claude Code in as `account_id`. Raises CredentialsError."""
        target = self.get(account_id)
        if target is None:
            raise CredentialsError("no such saved account")
        if self.sync_active() == account_id:
            return

        # Bring the target's own copy up to date while it is still ours alone.
        fresh = self.store_for(account_id).ensure_fresh()
        if fresh.expired():
            raise CredentialsError("the saved session has expired - sign in again")

        with _FileLock(self.main_store.state_dir / "refresh.lock"):
            found = self._active_oauth()
            path = self.main_store.resolved_path() or self.main_store.paths[-1]
            raw = found[0] if found else {}
            if found:
                self.sync_active()  # the outgoing account keeps its newest tokens
                self.main_store.backup_now(path)
            saved = json.loads(target.path.read_text(encoding="utf-8"))
            raw[OAUTH_KEY] = saved[OAUTH_KEY]  # every other key is untouched
            _write_json(path, raw)

        self._stores.pop(account_id, None)
        self.active_id = account_id
        log.info("Claude Code switched to %s", target.email)

    def remove(self, account_id: str) -> None:
        if account_id == self.active_id:
            raise CredentialsError("the active account cannot be removed")
        account = self.get(account_id)
        if account is not None:
            account.path.unlink(missing_ok=True)
        self._stores.pop(account_id, None)
