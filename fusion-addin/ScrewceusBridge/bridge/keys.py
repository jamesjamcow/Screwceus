"""Shared-secret key files in the Screwceus app-support directory.

The directory is created 0700 and key files 0600 (docs/contracts.md, "Local files").
A key is 32 lowercase hex characters.
"""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path

_KEY_RE = re.compile(r"^[0-9a-f]{32}$")


def is_valid_key(value: str) -> bool:
    return bool(_KEY_RE.match(value))


def ensure_private_dir(path: Path) -> None:
    """Create ``path`` (and parents) if missing; a directory we create gets mode 0700."""
    if path.is_dir():
        return
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def read_key(path: Path) -> str | None:
    """The key in ``path``, or None when the file is missing, unreadable or malformed."""
    try:
        value = path.read_text(encoding="ascii").strip().lower()
    except (OSError, UnicodeDecodeError):
        return None
    return value if is_valid_key(value) else None


def _write_new(path: Path, key: str) -> bool:
    """Create ``path`` exclusively with mode 0600. False if it already exists."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    try:
        os.write(fd, key.encode("ascii"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return True


def _replace(path: Path, key: str) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, key.encode("ascii"))
    finally:
        os.close(fd)
    os.replace(tmp, path)


def load_or_create_key(path: Path) -> str:
    """Read the key at ``path``, creating it (and its 0700 directory) if missing.

    A malformed file is replaced with a fresh key. An existing file with looser permissions
    is tightened to 0600.
    """
    ensure_private_dir(path.parent)
    existing = read_key(path)
    if existing is not None:
        _tighten(path)
        return existing
    key = secrets.token_hex(16)
    if _write_new(path, key):
        return key
    # The file exists: either someone else just created it, or its content is malformed.
    existing = read_key(path)
    if existing is not None:
        _tighten(path)
        return existing
    _replace(path, key)
    return key


def _tighten(path: Path) -> None:
    try:
        if path.stat().st_mode & 0o077:
            os.chmod(path, 0o600)
    except OSError:
        pass
