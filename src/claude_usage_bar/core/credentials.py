"""Reads the OAuth token Claude Code stores on this machine, and renews it
without ever stealing the session from Claude Code itself.

Anthropic rotates refresh tokens: using one invalidates it and hands back a new
one. If two programs renew concurrently, the loser's token dies and the user has
to run `claude login` again. The protocol here makes that practically
impossible:

  1. Only act when the access token is within `SKEW` seconds of expiry.
  2. Take a file lock, then re-read - Claude Code may have just renewed it.
  3. If any Claude Code process is alive, do nothing and let it renew - for
     up to `PEER_GRACE_SECONDS` past expiry. An idle session never renews, and
     a token that has stayed dead that long is one nobody is renewing.
  4. Otherwise we are alone: back up, POST, and swap the file atomically,
     preserving every other key in it (mcpOAuth and friends).

`read_only=True` disables step 4 completely for users who want zero risk.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Self

# Claude Code's public OAuth client id. Confirmed against the live
# /api/oauth/profile response, which reports it as `application.uuid`.
CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
TOKEN_URL = "https://console.anthropic.com/v1/oauth/token"

OAUTH_KEY = "claudeAiOauth"
SKEW_SECONDS = 120
#: How long past expiry we keep waiting for a running Claude Code to renew.
PEER_GRACE_SECONDS = 600
LOCK_STALE_SECONDS = 60
MAX_BACKUPS = 5


class CredentialsError(Exception):
    pass


class NoCredentials(CredentialsError):
    """Claude Code has never logged in on this machine."""


class TokenExpired(CredentialsError):
    """Token is past expiry and we could not (or must not) renew it."""

    def __init__(self, message: str, *, peer_active: bool = False) -> None:
        super().__init__(message)
        self.peer_active = peer_active


class RefreshFailed(CredentialsError):
    """The refresh call itself failed. Nothing on disk was modified."""


def _ms_to_dt(value: object) -> datetime | None:
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000.0, tz=UTC)


@dataclass(frozen=True)
class Credentials:
    access_token: str
    refresh_token: str | None
    expires_at: datetime | None
    refresh_expires_at: datetime | None
    subscription_type: str | None
    rate_limit_tier: str | None
    source: Path | None

    def expired(self, skew_seconds: int = SKEW_SECONDS) -> bool:
        if self.expires_at is None:
            return False  # no expiry recorded: assume usable, the API will tell us
        return datetime.now(UTC) >= self.expires_at - timedelta(seconds=skew_seconds)

    @property
    def refreshable(self) -> bool:
        if not self.refresh_token:
            return False
        return not (
            self.refresh_expires_at and datetime.now(UTC) >= self.refresh_expires_at
        )

    @property
    def plan_label(self) -> str | None:
        """'max' + 'default_claude_max_5x' -> 'Claude Max 5x'."""
        if not self.subscription_type:
            return None
        tier = (self.rate_limit_tier or "").lower()
        base = {"max": "Claude Max", "pro": "Claude Pro", "team": "Claude Team"}.get(
            self.subscription_type.lower(), f"Claude {self.subscription_type.title()}"
        )
        for marker, suffix in (("20x", "20x"), ("5x", "5x")):
            if marker in tier:
                return f"{base} {suffix}"
        return base

    @staticmethod
    def from_oauth_dict(data: dict, source: Path | None) -> Credentials:
        return Credentials(
            access_token=str(data.get("accessToken") or ""),
            refresh_token=data.get("refreshToken") or None,
            expires_at=_ms_to_dt(data.get("expiresAt")),
            refresh_expires_at=_ms_to_dt(data.get("refreshTokenExpiresAt")),
            subscription_type=data.get("subscriptionType") or None,
            rate_limit_tier=data.get("rateLimitTier") or None,
            source=source,
        )


def default_credential_paths() -> list[Path]:
    """Where Claude Code may have put `.credentials.json`, in priority order."""
    paths: list[Path] = []
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if config_dir:
        paths.append(Path(config_dir) / ".credentials.json")
    paths.append(Path.home() / ".claude" / ".credentials.json")
    return paths


class _FileLock:
    """Cooperative lock guarding the refresh. Breaks locks left by crashes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: int | None = None

    def __enter__(self) -> Self:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + 10
        while True:
            try:
                self._fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self._fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    age = 0.0
                if age > LOCK_STALE_SECONDS:
                    self.path.unlink(missing_ok=True)
                    continue
                if time.time() > deadline:
                    # `from None`: the FileExistsError is how the lock works, not
                    # a failure worth chaining into the traceback.
                    raise RefreshFailed(
                        "refresh lock is held by another instance"
                    ) from None
                time.sleep(0.2)

    def __exit__(self, *exc) -> None:
        if self._fd is not None:
            os.close(self._fd)
        self.path.unlink(missing_ok=True)


class CredentialStore:
    """Loads credentials and, when safe, renews them in place.

    `is_peer_active` reports whether Claude Code is running; the Win32
    implementation is injected by the app so this module stays platform-free.
    """

    def __init__(
        self,
        *,
        state_dir: Path,
        paths: Sequence[Path] | None = None,
        fallback_loaders: Iterable[Callable[[], dict | None]] = (),
        is_peer_active: Callable[[], bool] = lambda: False,
        read_only: bool = False,
    ) -> None:
        self.state_dir = state_dir
        self.paths = list(paths) if paths is not None else default_credential_paths()
        self.fallback_loaders = list(fallback_loaders)
        self.is_peer_active = is_peer_active
        self.read_only = read_only
        self._resolved: Path | None = None

    # ---------------------------------------------------------------- loading

    def resolved_path(self) -> Path | None:
        """The file we are actually reading, re-checked if it disappeared."""
        if self._resolved and self._resolved.exists():
            return self._resolved
        for path in self.paths:
            if path.exists():
                self._resolved = path
                return path
        self._resolved = None
        return None

    def _read_raw(self) -> tuple[dict, Path | None]:
        path = self.resolved_path()
        if path is not None:
            try:
                return json.loads(path.read_text(encoding="utf-8")), path
            except (OSError, json.JSONDecodeError) as exc:
                raise CredentialsError(f"could not read the credentials file: {exc}") from exc
        for loader in self.fallback_loaders:
            data = loader()
            if data:
                return data, None
        raise NoCredentials(
            "no Claude Code credentials found - run `claude login` once"
        )

    def load(self) -> Credentials:
        raw, path = self._read_raw()
        oauth = raw.get(OAUTH_KEY)
        if not isinstance(oauth, dict) or not oauth.get("accessToken"):
            raise NoCredentials("the credentials file holds no Claude session")
        return Credentials.from_oauth_dict(oauth, path)

    # -------------------------------------------------------------- refreshing

    def ensure_fresh(self) -> Credentials:
        """Return a usable token, renewing it only when that is the safe move."""
        creds = self.load()
        if not creds.expired():
            return creds

        if self.read_only:
            raise TokenExpired("token expired (read-only mode)")

        if self.is_peer_active() and not self._peer_grace_over(creds):
            # Claude Code is running and renews when it is next used. Stepping
            # aside here is what keeps the protocol race-free.
            raise TokenExpired(
                "token expired, waiting for Claude Code to renew it",
                peer_active=True,
            )

        if not creds.refreshable:
            raise TokenExpired("the refresh token has expired too - sign in again")

        with _FileLock(self.state_dir / "refresh.lock"):
            creds = self.load()  # someone may have renewed while we waited
            if not creds.expired():
                return creds
            if self.is_peer_active() and not self._peer_grace_over(creds):
                raise TokenExpired(
                    "token expired, waiting for Claude Code to renew it",
                    peer_active=True,
                )
            return self._refresh_locked(creds)

    @staticmethod
    def _peer_grace_over(creds: Credentials) -> bool:
        """An idle Claude Code session never renews, so waiting on it forever
        leaves the bar blank. Once the token has been dead for a while nobody is
        renewing it, and doing it ourselves can no longer race anyone."""
        if creds.expires_at is None:
            return False
        dead_for = (datetime.now(UTC) - creds.expires_at).total_seconds()
        return dead_for >= PEER_GRACE_SECONDS

    def _refresh_locked(self, creds: Credentials) -> Credentials:
        assert creds.refresh_token
        payload = _post_refresh(creds.refresh_token)

        path = self.resolved_path()
        if path is None:
            # Token came from a fallback loader we cannot write back to.
            raise RefreshFailed("the credentials file is not writable")

        self._backup(path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        oauth = dict(raw.get(OAUTH_KEY) or {})

        oauth["accessToken"] = payload["access_token"]
        if payload.get("refresh_token"):
            oauth["refreshToken"] = payload["refresh_token"]
        if payload.get("expires_in"):
            oauth["expiresAt"] = int(time.time() * 1000) + int(payload["expires_in"]) * 1000
        if payload.get("scope"):
            oauth["scopes"] = payload["scope"].split()
        raw[OAUTH_KEY] = oauth  # every other key (mcpOAuth, ...) is untouched

        tmp = path.with_suffix(path.suffix + ".claudebar.tmp")
        tmp.write_text(json.dumps(raw, indent=2), encoding="utf-8")
        os.replace(tmp, path)  # atomic on NTFS

        refreshed = self.load()
        if refreshed.expired():
            raise RefreshFailed("the token still looks expired after renewal")
        return refreshed

    def backup_now(self, path: Path) -> None:
        """Keep a copy before someone else (an account switch) rewrites the file."""
        self._backup(path)

    def _backup(self, path: Path) -> None:
        backups = self.state_dir / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        # Local time on purpose: this stamp is only ever read by a human
        # scanning the backups folder for the one from "this morning".
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")  # noqa: DTZ005
        shutil.copy2(path, backups / f"credentials-{stamp}.json")
        shutil.copy2(path, self.state_dir / "credentials.backup.json")
        stale = sorted(backups.glob("credentials-*.json"))[:-MAX_BACKUPS]
        for old in stale:
            old.unlink(missing_ok=True)

    def restore_backup(self) -> Path:
        """Undo a bad refresh: put the newest backup back in place."""
        backup = self.state_dir / "credentials.backup.json"
        path = self.resolved_path() or (self.paths[-1] if self.paths else None)
        if not backup.exists() or path is None:
            raise CredentialsError("no backup to restore")
        shutil.copy2(backup, path)
        return path


def _post_refresh(refresh_token: str, *, timeout: float = 20.0) -> dict:
    body = json.dumps(
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": CLIENT_ID,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        TOKEN_URL,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "claude-usage-bar/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise RefreshFailed(f"yenileme reddedildi (HTTP {exc.code}): {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RefreshFailed(f"renewal request failed: {exc}") from exc

    if not data.get("access_token"):
        raise RefreshFailed("the renewal response carries no access_token")
    return data
