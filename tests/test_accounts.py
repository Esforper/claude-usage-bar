"""Tests for the saved-account store.

What matters is who may renew which token: the active account only through
`.credentials.json`, every other one only through its saved copy - and that a
switch never loses the outgoing account's tokens or the file's other keys.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from claude_usage_bar.core import accounts as accounts_mod
from claude_usage_bar.core.accounts import AccountStore
from claude_usage_bar.core.credentials import CredentialsError, CredentialStore

HOUR_MS = 3600 * 1000
PROFILES = {
    "access-a": {"id": "uuid-a", "email": "a@example.com"},
    "access-b": {"id": "uuid-b", "email": "b@example.com"},
}


def oauth(access: str, refresh: str) -> dict:
    return {
        "accessToken": access,
        "refreshToken": refresh,
        "expiresAt": int(time.time() * 1000) + 6 * HOUR_MS,
        "refreshTokenExpiresAt": int(time.time() * 1000) + 20 * 24 * HOUR_MS,
        "subscriptionType": "pro",
    }


def write_active(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps({"claudeAiOauth": data, "mcpOAuth": {"srv": {"accessToken": "keep-me"}}}),
        encoding="utf-8",
    )


@pytest.fixture
def setup(tmp_path, monkeypatch):
    calls: list[str] = []

    def fake_profile(token: str, **kw) -> dict:
        calls.append(token)
        if token not in PROFILES:
            raise CredentialsError("unknown token")
        return dict(PROFILES[token])

    monkeypatch.setattr(accounts_mod, "fetch_profile", fake_profile)
    creds = tmp_path / ".credentials.json"
    main = CredentialStore(state_dir=tmp_path / "state", paths=[creds])
    store = AccountStore(tmp_path / "accounts", main)
    return store, creds, calls


def test_a_new_login_is_saved_once(setup):
    store, creds, calls = setup
    write_active(creds, oauth("access-a", "refresh-a"))

    assert store.sync_active() == "uuid-a"
    assert store.sync_active() == "uuid-a"
    assert calls == ["access-a"]  # matched locally the second time
    assert [a.email for a in store.list()] == ["a@example.com"]


def test_renewed_active_tokens_are_mirrored(setup):
    store, creds, calls = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()

    # Claude Code renews: new access token, same refresh token.
    write_active(creds, oauth("access-a2", "refresh-a"))
    assert store.sync_active() == "uuid-a"
    saved = json.loads(store.get("uuid-a").path.read_text(encoding="utf-8"))
    assert saved["claudeAiOauth"]["accessToken"] == "access-a2"
    assert calls == ["access-a"]


def test_active_account_is_never_renewed_through_its_mirror(setup):
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    assert store.store_for("uuid-a") is store.main_store
    assert store.store_for("") is store.main_store


def test_switch_keeps_both_accounts_and_other_keys(setup):
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    write_active(creds, oauth("access-b", "refresh-b"))  # `claude /login` as B
    store.sync_active()
    assert store.active_id == "uuid-b"
    assert store.store_for("uuid-a") is not store.main_store

    store.make_active("uuid-a")

    raw = json.loads(creds.read_text(encoding="utf-8"))
    assert raw["claudeAiOauth"]["accessToken"] == "access-a"
    assert raw["mcpOAuth"] == {"srv": {"accessToken": "keep-me"}}
    assert store.active_id == "uuid-a"
    b = json.loads(store.get("uuid-b").path.read_text(encoding="utf-8"))
    assert b["claudeAiOauth"]["refreshToken"] == "refresh-b"


def test_the_active_account_cannot_be_removed(setup):
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    with pytest.raises(CredentialsError):
        store.remove("uuid-a")
