"""Tests for the credential store.

The important ones are about what the store refuses to do. Renewing a token
while Claude Code is also renewing it would rotate the refresh token out from
under it and force the user to log in again, so "does not touch the file" is the
property worth pinning down.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from claude_usage_bar.core import credentials as creds_mod
from claude_usage_bar.core.credentials import (
    CredentialStore,
    NoCredentials,
    TokenExpired,
)

HOUR_MS = 3600 * 1000


def write_credentials(path: Path, *, expires_in_ms: int, access: str = "access-1") -> None:
    path.write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": access,
                    "refreshToken": "refresh-1",
                    "expiresAt": int(time.time() * 1000) + expires_in_ms,
                    "refreshTokenExpiresAt": int(time.time() * 1000) + 20 * 24 * HOUR_MS,
                    "scopes": ["user:inference"],
                    "subscriptionType": "max",
                    "rateLimitTier": "default_claude_max_5x",
                },
                "mcpOAuth": {"some-server": {"accessToken": "keep-me"}},
            },
            indent=2,
        ),
        encoding="utf-8",
    )


@pytest.fixture
def store_factory(tmp_path):
    def build(*, expires_in_ms=6 * HOUR_MS, peer=False, read_only=False):
        creds_file = tmp_path / ".credentials.json"
        write_credentials(creds_file, expires_in_ms=expires_in_ms)
        state = tmp_path / "state"
        state.mkdir(exist_ok=True)
        store = CredentialStore(
            state_dir=state,
            paths=[creds_file],
            is_peer_active=lambda: peer,
            read_only=read_only,
        )
        return store, creds_file

    return build


def test_loads_the_claude_code_session(store_factory):
    store, _ = store_factory()
    creds = store.load()

    assert creds.access_token == "access-1"
    assert creds.plan_label == "Claude Max 5x"
    assert creds.refreshable is True
    assert creds.expired() is False


def test_missing_file_is_reported_as_no_credentials(tmp_path):
    store = CredentialStore(state_dir=tmp_path, paths=[tmp_path / "nope.json"])
    with pytest.raises(NoCredentials):
        store.load()


def test_token_counts_as_expired_inside_the_skew_window(store_factory):
    store, _ = store_factory(expires_in_ms=60 * 1000)  # 60s left, skew is 120s
    assert store.load().expired() is True


def test_fresh_token_is_returned_untouched(store_factory):
    store, path = store_factory()
    before = path.read_text(encoding="utf-8")

    assert store.ensure_fresh().access_token == "access-1"
    assert path.read_text(encoding="utf-8") == before


def test_never_renews_while_claude_code_is_running(store_factory, monkeypatch):
    """The whole race-avoidance strategy in one test: just past expiry, a
    running Claude Code is the one expected to renew."""
    store, path = store_factory(expires_in_ms=-60 * 1000, peer=True)
    before = path.read_text(encoding="utf-8")

    def explode(*args, **kwargs):
        raise AssertionError("must not renew while Claude Code is running")

    monkeypatch.setattr(creds_mod, "_post_refresh", explode)

    with pytest.raises(TokenExpired) as excinfo:
        store.ensure_fresh()

    assert excinfo.value.peer_active is True
    assert path.read_text(encoding="utf-8") == before


def test_takes_over_once_an_idle_claude_code_lets_the_token_stay_dead(
    store_factory, monkeypatch
):
    """An idle session never renews; waiting on it forever left the bar blank."""
    store, _ = store_factory(
        expires_in_ms=-(creds_mod.PEER_GRACE_SECONDS + 60) * 1000, peer=True
    )
    monkeypatch.setattr(
        creds_mod,
        "_post_refresh",
        lambda token, **kw: {"access_token": "access-2", "expires_in": 3600},
    )

    assert store.ensure_fresh().access_token == "access-2"


def test_read_only_mode_never_renews(store_factory, monkeypatch):
    store, path = store_factory(expires_in_ms=-HOUR_MS, read_only=True)
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        creds_mod, "_post_refresh", lambda *a, **k: pytest.fail("must not renew")
    )

    with pytest.raises(TokenExpired) as excinfo:
        store.ensure_fresh()

    assert excinfo.value.peer_active is False
    assert path.read_text(encoding="utf-8") == before


def test_renews_when_alone_and_keeps_every_other_key(store_factory, monkeypatch):
    store, path = store_factory(expires_in_ms=-HOUR_MS, peer=False)
    monkeypatch.setattr(
        creds_mod,
        "_post_refresh",
        lambda token, **kw: {
            "access_token": "access-2",
            "refresh_token": "refresh-2",
            "expires_in": 12 * 3600,
            "scope": "user:inference user:profile",
        },
    )

    creds = store.ensure_fresh()
    assert creds.access_token == "access-2"
    assert creds.expired() is False

    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["claudeAiOauth"]["refreshToken"] == "refresh-2"
    assert raw["claudeAiOauth"]["subscriptionType"] == "max"  # untouched field
    assert raw["mcpOAuth"] == {"some-server": {"accessToken": "keep-me"}}


def test_renewal_backs_up_the_original_first(store_factory, monkeypatch):
    store, _ = store_factory(expires_in_ms=-HOUR_MS)
    monkeypatch.setattr(
        creds_mod,
        "_post_refresh",
        lambda token, **kw: {"access_token": "access-2", "expires_in": 3600},
    )

    store.ensure_fresh()

    backup = store.state_dir / "credentials.backup.json"
    assert backup.exists()
    assert json.loads(backup.read_text(encoding="utf-8"))["claudeAiOauth"][
        "accessToken"
    ] == "access-1"


def test_restore_backup_puts_the_old_token_back(store_factory, monkeypatch):
    store, path = store_factory(expires_in_ms=-HOUR_MS)
    monkeypatch.setattr(
        creds_mod,
        "_post_refresh",
        lambda token, **kw: {"access_token": "access-2", "expires_in": 3600},
    )
    store.ensure_fresh()
    assert json.loads(path.read_text(encoding="utf-8"))["claudeAiOauth"][
        "accessToken"
    ] == "access-2"

    store.restore_backup()
    assert json.loads(path.read_text(encoding="utf-8"))["claudeAiOauth"][
        "accessToken"
    ] == "access-1"


def test_dead_refresh_token_asks_for_a_new_login(tmp_path):
    creds_file = tmp_path / ".credentials.json"
    creds_file.write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": "access-1",
                    "refreshToken": "refresh-1",
                    "expiresAt": int(time.time() * 1000) - HOUR_MS,
                    "refreshTokenExpiresAt": int(time.time() * 1000) - HOUR_MS,
                }
            }
        ),
        encoding="utf-8",
    )
    store = CredentialStore(
        state_dir=tmp_path, paths=[creds_file], is_peer_active=lambda: False
    )
    with pytest.raises(TokenExpired):
        store.ensure_fresh()
