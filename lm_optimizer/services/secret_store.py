"""Protect secrets kept in the local settings table.

Windows encrypts them for the signed-in account with DPAPI, so a copied
database file is useless on another computer or for another user. macOS and
Linux have no equivalent without a keyring dependency; there the database is
readable by its owner only (see ``DatabaseManager``).

Assumption: a program already running as this user can read the secret on every
system. That is outside what an application can prevent.
"""

from __future__ import annotations

import base64
import sys

_PREFIX = "dpapi:"


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buffer = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ui_forbidden = 0x1
    if not call(ctypes.byref(source), None, None, None, None, ui_forbidden, ctypes.byref(result)):
        raise OSError(ctypes.get_last_error(), "Windows data protection failed")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


def protect(secret: str) -> str:
    """Return the form that may be written to disk."""
    if not secret or sys.platform != "win32" or secret.startswith(_PREFIX):
        return secret
    return _PREFIX + base64.b64encode(_dpapi(secret.encode("utf-8"), protect=True)).decode("ascii")


def reveal(stored: str) -> str:
    """Return the usable secret; ``""`` when it belongs to another account."""
    if not stored.startswith(_PREFIX):
        return stored
    if sys.platform != "win32":
        return ""
    try:
        return _dpapi(base64.b64decode(stored[len(_PREFIX):]), protect=False).decode("utf-8")
    except (OSError, ValueError):
        return ""



def protect_stored_secrets() -> None:
    """Encrypt a key saved in plain text by an older version."""
    from lm_optimizer.database.repositories import settings_repo

    stored = settings_repo.get("unsloth_api_key", "") or ""
    if stored and protect(stored) != stored:
        settings_repo.set("unsloth_api_key", protect(stored))
