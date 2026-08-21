"""Fallback credential source: Windows Credential Manager.

Most Windows installs keep the token in `~/.claude/.credentials.json`, but some
store it here instead. Read-only - renewal always writes back to the file.
"""

from __future__ import annotations

import ctypes
import json
import logging

from ._win import CREDENTIAL, CRED_TYPE_GENERIC, advapi32

log = logging.getLogger(__name__)

TARGETS = ("Claude Code-credentials", "Claude Code")


def _read_target(target: str) -> dict | None:
    pointer = ctypes.POINTER(CREDENTIAL)()
    if not advapi32.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        return None
    try:
        cred = pointer.contents
        if not cred.CredentialBlobSize or not cred.CredentialBlob:
            return None
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
    finally:
        advapi32.CredFree(pointer)

    for encoding in ("utf-16-le", "utf-8"):
        try:
            return json.loads(blob.decode(encoding).rstrip("\x00"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None


def load() -> dict | None:
    """Return the parsed credential blob, or None if nothing usable is stored."""
    for target in TARGETS:
        try:
            data = _read_target(target)
        except OSError as exc:
            log.debug("CredReadW failed (%s): %s", target, exc)
            continue
        if isinstance(data, dict) and data:
            log.info("kimlik bilgisi Credential Manager'dan okundu: %s", target)
            return data
    return None
