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


def test_last_reading_is_kept_per_account(setup):
    from claude_usage_bar.core.models import LimitWindow, UsageSnapshot

    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    snapshot = UsageSnapshot(
        five_hour=LimitWindow("five_hour", "5-hour", 12.0),
        seven_day=LimitWindow("seven_day", "Weekly", 34.0),
    )
    assert store.load_usage("uuid-a") is None

    store.save_usage("uuid-a", snapshot)
    cached = store.load_usage("uuid-a")
    assert cached is not None and cached.seven_day.percent == 34.0


# ----------------------------------------------------- Claude Code's identity


def write_config(path: Path, account_uuid: str, email: str) -> None:
    path.write_text(
        json.dumps(
            {
                "numStartups": 7,
                "projects": {"D:/x": {"allowedTools": []}},
                "oauthAccount": {
                    "accountUuid": account_uuid,
                    "emailAddress": email,
                    "organizationUuid": f"org-{account_uuid}",
                },
            }
        ),
        encoding="utf-8",
    )


def test_switch_rewrites_oauth_account_and_keeps_other_config_keys(setup, tmp_path):
    store, creds, _ = setup
    config = tmp_path / ".claude.json"
    write_active(creds, oauth("access-a", "refresh-a"))
    write_config(config, "uuid-a", "a@example.com")
    store.sync_active()
    write_active(creds, oauth("access-b", "refresh-b"))
    write_config(config, "uuid-b", "b@example.com")
    store.sync_active()

    store.make_active("uuid-a")

    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["oauthAccount"] == {
        "accountUuid": "uuid-a",
        "emailAddress": "a@example.com",
        "organizationUuid": "org-uuid-a",
    }
    assert data["numStartups"] == 7 and "D:/x" in data["projects"]


def test_identity_is_not_captured_from_another_account(setup, tmp_path):
    """The desktop app can relabel the shared config with its own account."""
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    write_config(tmp_path / ".claude.json", "uuid-other", "x@example.com")
    store.sync_active()
    saved = json.loads(store.get("uuid-a").path.read_text(encoding="utf-8"))
    assert "oauthAccount" not in saved


def test_switch_without_saved_identity_writes_a_minimal_one(setup, tmp_path):
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    write_active(creds, oauth("access-b", "refresh-b"))
    store.sync_active()

    store.make_active("uuid-a")

    data = json.loads((tmp_path / ".claude.json").read_text(encoding="utf-8"))
    assert data["oauthAccount"] == {"accountUuid": "uuid-a", "emailAddress": "a@example.com"}


def test_unreadable_config_stops_the_switch_before_any_write(setup, tmp_path):
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    write_active(creds, oauth("access-b", "refresh-b"))
    store.sync_active()
    (tmp_path / ".claude.json").write_text("{torn", encoding="utf-8")

    with pytest.raises(CredentialsError):
        store.make_active("uuid-a")

    raw = json.loads(creds.read_text(encoding="utf-8"))
    assert raw["claudeAiOauth"]["accessToken"] == "access-b"
    assert (tmp_path / ".claude.json").read_text(encoding="utf-8") == "{torn"


def test_a_live_claude_code_lock_blocks_the_switch(tmp_path, monkeypatch):
    from claude_usage_bar.core import claude_config

    home = tmp_path / ".claude"
    (home / ".oauth_refresh.lock").mkdir(parents=True)  # held right now
    with (
        pytest.raises(claude_config.ClaudeBusy),
        claude_config.claude_locks(home, tmp_path / ".claude.json", timeout_s=0.3),
    ):
        pass


def test_a_stale_claude_code_lock_is_taken_over(tmp_path):
    import os

    from claude_usage_bar.core import claude_config

    home = tmp_path / ".claude"
    lock = home / ".oauth_refresh.lock"
    lock.mkdir(parents=True)
    old = time.time() - 120
    os.utime(lock, (old, old))
    with claude_config.claude_locks(home, tmp_path / ".claude.json", timeout_s=0.3):
        assert lock.is_dir()
    assert not lock.exists()
    assert not (tmp_path / ".claude.lock").exists()
    assert not (tmp_path / ".claude.json.lock").exists()


def test_default_home_uses_claude_json_beside_it(monkeypatch, tmp_path):
    from claude_usage_bar.core import claude_config

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert claude_config.global_config_path(tmp_path / ".claude") == tmp_path / ".claude.json"
    custom = tmp_path / "custom"
    assert claude_config.global_config_path(custom) == custom / ".claude.json"


# ------------------------------------------------------- scratch sign-in


def identity(uuid: str, email: str) -> dict:
    return {"accountUuid": uuid, "emailAddress": email, "organizationUuid": f"org-{uuid}"}


def test_sign_in_adds_an_account_without_touching_the_live_session(setup):
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    before = creds.read_text(encoding="utf-8")

    account, saved = store.add_sign_in(
        oauth("access-c", "refresh-c"), identity("uuid-c", "c@example.com")
    )

    assert saved and account.email == "c@example.com"
    assert creds.read_text(encoding="utf-8") == before
    data = json.loads(account.path.read_text(encoding="utf-8"))
    assert data["oauthAccount"]["accountUuid"] == "uuid-c"
    assert store.active_id == "uuid-a"


def test_sign_in_replaces_a_dead_saved_session(setup):
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    write_active(creds, oauth("access-b", "refresh-b"))
    store.sync_active()  # A now lives only in its saved copy

    store.add_sign_in(oauth("access-a9", "refresh-a9"), identity("uuid-a", "a@example.com"))

    data = json.loads(store.get("uuid-a").path.read_text(encoding="utf-8"))
    assert data["claudeAiOauth"]["refreshToken"] == "refresh-a9"


def test_sign_in_as_the_active_account_changes_nothing(setup):
    store, creds, _ = setup
    write_active(creds, oauth("access-a", "refresh-a"))
    store.sync_active()
    _, saved = store.add_sign_in(
        oauth("access-a9", "refresh-a9"), identity("uuid-a", "a@example.com")
    )
    assert not saved
    data = json.loads(store.get("uuid-a").path.read_text(encoding="utf-8"))
    assert data["claudeAiOauth"]["refreshToken"] == "refresh-a"


def test_sign_in_env_points_claude_at_the_scratch_folder(tmp_path):
    from claude_usage_bar.core import signin

    env = signin.sign_in_env(
        tmp_path,
        {"PATH": "p", "CLAUDE_CODE_FORCE_WINDOWS_CREDMAN": "1", "ANTHROPIC_API_KEY": "k"},
    )
    assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path)
    assert env["ANTHROPIC_CONFIG_DIR"] == str(tmp_path / "anthropic")
    assert env["BROWSER"] == "true" and env["PATH"] == "p"
    assert "CLAUDE_CODE_FORCE_WINDOWS_CREDMAN" not in env
    assert "ANTHROPIC_API_KEY" not in env


def test_read_result_needs_both_identity_and_tokens(tmp_path):
    from claude_usage_bar.core import signin

    with pytest.raises(CredentialsError):
        signin.read_result(tmp_path)
    (tmp_path / ".claude.json").write_text(
        json.dumps({"oauthAccount": identity("uuid-c", "c@example.com")}), encoding="utf-8"
    )
    with pytest.raises(CredentialsError):
        signin.read_result(tmp_path)
    (tmp_path / ".credentials.json").write_text(
        json.dumps({"claudeAiOauth": oauth("access-c", "refresh-c")}), encoding="utf-8"
    )
    result = signin.read_result(tmp_path)
    assert result.account_id == "uuid-c" and result.email == "c@example.com"


def test_a_desktop_relabel_of_the_config_is_put_back(setup, tmp_path):
    """Desktop on one account, terminal on another: the label follows the
    terminal's tokens, every other key is kept."""
    store, creds, _ = setup
    config = tmp_path / ".claude.json"
    write_active(creds, oauth("access-a", "refresh-a"))
    write_config(config, "uuid-a", "a@example.com")
    store.sync_active()  # identity of A saved

    write_config(config, "uuid-b", "b@example.com")  # the desktop app relabels
    assert store.sync_active() == "uuid-a"

    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["oauthAccount"]["accountUuid"] == "uuid-a"
    assert data["numStartups"] == 7
    assert not (tmp_path / ".claude.json.lock").exists()
