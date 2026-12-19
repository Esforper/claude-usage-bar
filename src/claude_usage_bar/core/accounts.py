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
`.credentials.json`, every other key in that file left as it was. Claude Code
also names the signed-in account in its global config (`oauthAccount` in
`~/.claude.json`), so the switch rewrites that key too, and does both while
holding Claude Code's own locks (see `claude_config.py`).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import claude_config
from .claude_config import ACCOUNT_KEY
from .credentials import (
    OAUTH_KEY,
    Credentials,
    CredentialsError,
    CredentialStore,
    _FileLock,
)
from .models import UsageSnapshot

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
    org = data.get("organization") or {}
    identity = {
        "accountUuid": str(account_id),
        "emailAddress": str(email),
        "organizationUuid": org.get("uuid"),
        "organizationName": org.get("name"),
        "displayName": account.get("display_name"),
        "fullName": account.get("full_name"),
    }
    return {
        "id": str(account_id),
        "email": str(email),
        ACCOUNT_KEY: {k: v for k, v in identity.items() if v is not None},
    }


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)  # atomic on NTFS


def _safe_name(account_id: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in account_id)


class AccountStore:
    """The saved accounts, and which of them Claude Code is signed in with."""

    def __init__(
        self, root: Path, main_store: CredentialStore, *, config_path: Path | None = None
    ) -> None:
        self.root = root
        self.main_store = main_store
        self._config_path_override = config_path
        self.active_id: str | None = None
        self._stores: dict[str, CredentialStore] = {}
        # The poller syncs from its worker thread and the app on every change
        # of `.credentials.json`; one at a time.
        self._lock = threading.RLock()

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

    def _credentials_path(self) -> Path:
        return self.main_store.resolved_path() or self.main_store.paths[-1]

    def config_path(self) -> Path:
        """Claude Code's global config, the one holding `oauthAccount`."""
        if self._config_path_override is not None:
            return self._config_path_override
        return claude_config.global_config_path(self._credentials_path().parent)

    def _capture_identity(self, path: Path, account_id: str) -> None:
        """Keep Claude Code's `oauthAccount` for this account, so a later switch
        back can restore it exactly. Only taken when it names this account: the
        desktop app can relabel the shared config with its own account."""
        live = claude_config.read_account(self.config_path())
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if live and live.get("accountUuid") == account_id:
            if saved.get(ACCOUNT_KEY) != live:
                saved[ACCOUNT_KEY] = live
                _write_json(path, saved)
            return
        if live and saved.get(ACCOUNT_KEY):
            self._restore_identity(saved[ACCOUNT_KEY])

    def _restore_identity(self, identity: dict) -> None:
        """Put the terminal account's name back into the shared config.

        The desktop app's Claude Code can relabel `oauthAccount` with the desktop
        account when it starts (claude-swap documents this for Claude Code
        2.1.322+), while `.credentials.json` still holds the terminal account.
        The tokens decide which account is in use, so the label follows them.
        That is what lets the desktop app and the terminal be on different
        accounts. Skipped, not waited for, while Claude Code holds its lock.
        """
        config_path = self.config_path()
        try:
            with claude_config.claude_locks(
                self._credentials_path().parent, config_path, timeout_s=1.0
            ):
                config = claude_config.read_config(config_path)
                live = config.get(ACCOUNT_KEY)
                if isinstance(live, dict) and live.get("accountUuid") == identity.get(
                    "accountUuid"
                ):
                    return
                config[ACCOUNT_KEY] = identity
                claude_config.write_config(config_path, config)
        except CredentialsError as exc:
            log.debug("terminal account label not restored: %s", exc)
            return
        log.info("restored the terminal account label %s", identity.get("emailAddress"))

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
        with self._lock:
            return self._sync_active()

    def _sync_active(self) -> str | None:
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
            meta = {"id": profile["id"], "email": profile["email"]}
            data = {OAUTH_KEY: oauth, META_KEY: meta}
            if profile.get(ACCOUNT_KEY):
                data[ACCOUNT_KEY] = profile[ACCOUNT_KEY]
            _write_json(path, data)
            self._capture_identity(path, profile["id"])
            self.active_id = profile["id"]
            return self.active_id

        saved = json.loads(account.path.read_text(encoding="utf-8"))
        if saved.get(OAUTH_KEY) != oauth:
            saved[OAUTH_KEY] = oauth
            _write_json(account.path, saved)
        self._capture_identity(account.path, account.id)
        self.active_id = account.id
        return account.id

    # -------------------------------------------------------------- switching

    def make_active(self, account_id: str) -> None:
        with self._lock:
            self._make_active(account_id)

    def _make_active(self, account_id: str) -> None:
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

        path = self._credentials_path()
        config_path = self.config_path()
        with (
            _FileLock(self.main_store.state_dir / "refresh.lock"),
            claude_config.claude_locks(path.parent, config_path),
        ):
            # Read the config first: one we cannot parse must not be replaced,
            # and nothing is written before we know that.
            config = claude_config.read_config(config_path)
            found = self._active_oauth()
            raw = found[0] if found else {}
            if found:
                self.sync_active()  # the outgoing account keeps its newest tokens
                self.main_store.backup_now(path)
            saved = json.loads(target.path.read_text(encoding="utf-8"))
            raw[OAUTH_KEY] = saved[OAUTH_KEY]  # every other key is untouched
            _write_json(path, raw)
            config[ACCOUNT_KEY] = saved.get(ACCOUNT_KEY) or {
                "accountUuid": target.id,
                "emailAddress": target.email,
            }
            claude_config.write_config(config_path, config)  # other keys untouched

        self._stores.pop(account_id, None)
        self.active_id = account_id
        log.info("Claude Code switched to %s", target.email)

    def add_sign_in(self, oauth: dict, identity: dict) -> tuple[Account, bool]:
        """Save a sign-in made outside Claude Code's live session (`signin.py`).

        A new account is added; a known one gets the fresh tokens, which is how
        an account whose saved session died is brought back. The active account
        is left alone: its live tokens are the ones in `.credentials.json`.
        Returns the account and whether anything was saved.
        """
        account_id = str(identity.get("accountUuid") or "")
        email = str(identity.get("emailAddress") or account_id)
        if not account_id:
            raise CredentialsError("the sign-in names no account")
        if account_id == self.sync_active():
            account = self.get(account_id)
            if account is not None:
                return account, False
        path = self.root / f"{_safe_name(account_id)}.json"
        meta = {"id": account_id, "email": email}
        _write_json(path, {OAUTH_KEY: oauth, META_KEY: meta, ACCOUNT_KEY: identity})
        self._stores.pop(account_id, None)
        log.info("added Claude account %s", email)
        account = self.get(account_id)
        assert account is not None
        return account, True

    def remove(self, account_id: str) -> None:
        if account_id == self.active_id:
            raise CredentialsError("the active account cannot be removed")
        account = self.get(account_id)
        if account is not None:
            account.path.unlink(missing_ok=True)
        self._usage_path(account_id).unlink(missing_ok=True)
        self._stores.pop(account_id, None)

    # ------------------------------------------------------------ last reading

    def _usage_path(self, account_id: str) -> Path:
        return self.root / "_usage" / f"{_safe_name(account_id)}.json"

    def save_usage(self, account_id: str, snapshot: UsageSnapshot) -> None:
        """Keep the latest good reading, so a restart or an account switch shows
        numbers straight away instead of an empty bar while the endpoint is
        rate-limiting us."""
        try:
            _write_json(self._usage_path(account_id), snapshot.to_dict())
        except OSError as exc:
            log.debug("could not cache usage: %s", exc)

    def load_usage(self, account_id: str) -> UsageSnapshot | None:
        try:
            data = json.loads(self._usage_path(account_id).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return UsageSnapshot.from_cache(data) if isinstance(data, dict) else None
