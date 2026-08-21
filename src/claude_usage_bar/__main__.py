"""Entry point and the handful of command line switches worth having.

There is no console when the app starts at logon, so `--diagnose` and
`--console` exist to make the thing debuggable from a terminal.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from . import logging_setup
from .config import Config, state_dir


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claude-usage-bar",
        description="Shows the Claude usage quota on the Windows taskbar.",
    )
    parser.add_argument("--console", action="store_true", help="also print the log to the console")
    parser.add_argument("--debug", action="store_true", help="verbose logging")
    parser.add_argument(
        "--hidden", action="store_true", help="start with the bar hidden, tray icon only"
    )
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="print taskbar, credential and usage diagnostics, then exit",
    )
    parser.add_argument(
        "--restore-creds",
        action="store_true",
        help="restore the last credentials backup (after a bad renewal)",
    )
    return parser


def _diagnose() -> int:
    from .core.credentials import CredentialStore, CredentialsError
    from .core.usage_client import fetch_usage, parse_snapshot
    from .platform_win import credential_manager, taskbar
    from .platform_win._win import set_dpi_awareness
    from .platform_win.processes import is_claude_code_running

    set_dpi_awareness()
    print("== taskbar ==")
    print(taskbar.describe())
    info = taskbar.find_taskbar()
    if info:
        for cls, rect in taskbar.enumerate_children(info.hwnd):
            print(f"   {cls:<52} {rect}")

    print("\n== processes ==")
    print(f"Claude Code running: {is_claude_code_running()}")

    print("\n== credentials ==")
    store = CredentialStore(
        state_dir=state_dir(),
        fallback_loaders=[credential_manager.load],
        is_peer_active=is_claude_code_running,
    )
    print(f"file: {store.resolved_path()}")
    try:
        creds = store.load()
    except CredentialsError as exc:
        print(f"ERROR: {exc}")
        return 1
    print(f"plan: {creds.plan_label}  tier: {creds.rate_limit_tier}")
    print(f"access token expiry : {creds.expires_at}  (expired: {creds.expired()})")
    print(f"refresh token expiry: {creds.refresh_expires_at}")

    print("\n== usage ==")
    try:
        creds = store.ensure_fresh()
        payload = fetch_usage(creds.access_token)
    except Exception as exc:  # noqa: BLE001 - diagnostics should report anything
        print(f"ERROR: {type(exc).__name__}: {exc}")
        return 1
    snapshot = parse_snapshot(payload, creds.plan_label)
    for window in (snapshot.five_hour, snapshot.seven_day, *snapshot.extras):
        print(f"{window.label:<24} {window.percent:>5.1f}%   {window.reset_text()}")
    print("\nraw response (first 600 characters):")
    print(json.dumps(payload, ensure_ascii=False)[:600])
    return 0


def _restore_creds() -> int:
    from .core.credentials import CredentialsError, CredentialStore

    store = CredentialStore(state_dir=state_dir())
    try:
        path = store.restore_backup()
    except CredentialsError as exc:
        print(f"ERROR: {exc}")
        return 1
    print(f"backup restored: {path}")
    return 0


def _force_utf8_console() -> None:
    """Windows consoles default to a codepage that mangles the "·" separator."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    args, remaining = _build_parser().parse_known_args(argv)
    if args.console or args.diagnose or args.restore_creds:
        _force_utf8_console()
    level = logging.DEBUG if args.debug else logging.INFO
    log_file = logging_setup.setup(state_dir(), level=level, console=args.console)

    if args.diagnose:
        return _diagnose()
    if args.restore_creds:
        return _restore_creds()

    if args.hidden:
        config = Config.load()
        config.hidden = True
        config.save()

    logging.getLogger(__name__).info("starting, log: %s", log_file)
    from .app import main as run_app

    return run_app([sys.argv[0], *remaining])


if __name__ == "__main__":
    sys.exit(main())
