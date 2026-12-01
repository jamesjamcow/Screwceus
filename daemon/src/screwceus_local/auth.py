"""Personal access token storage: macOS Keychain first, 0600 `token` file as fallback."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time

from . import paths

log = logging.getLogger(__name__)

KEYCHAIN_SERVICE = "com.screwceus.local"
KEYCHAIN_ACCOUNT = "api-token"


class TokenStore:
    """Reads are cached for a short while; the Keychain lookup costs a subprocess.

    The cache expires so a `screwceus-local login` run in another process reaches a running daemon.
    """

    REFRESH_S = 30.0

    def __init__(self, use_keychain: bool | None = None) -> None:
        if use_keychain is None:
            use_keychain = (
                sys.platform == "darwin"
                and shutil.which("security") is not None
                and not os.environ.get("SCREWCEUS_NO_KEYCHAIN")
            )
        self.use_keychain = use_keychain
        self._cached: str | None = None
        self._loaded = False
        self._read_at = 0.0

    def get(self) -> str | None:
        if not self._loaded or time.monotonic() - self._read_at > self.REFRESH_S:
            self._cached = self._read()
            self._loaded, self._read_at = True, time.monotonic()
        return self._cached

    def set(self, token: str) -> None:
        stored = False
        if self.use_keychain:
            stored = self._keychain_write(token)
        if stored:
            (paths.home() / "token").unlink(missing_ok=True)
        else:
            paths.write_private(paths.home() / "token", token + "\n")
        self._cached, self._loaded = token, True

    def clear(self) -> None:
        if self.use_keychain:
            subprocess.run(
                ["security", "delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", KEYCHAIN_ACCOUNT],
                capture_output=True, check=False,
            )
        (paths.home() / "token").unlink(missing_ok=True)
        self._cached, self._loaded = None, True

    def _read(self) -> str | None:
        # The file only exists when the last Keychain write failed, so it is newer than any Keychain item.
        try:
            from_file = (paths.home() / "token").read_text().strip()
        except OSError:
            from_file = ""
        if from_file:
            return from_file
        if self.use_keychain:
            result = subprocess.run(
                ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", KEYCHAIN_ACCOUNT, "-w"],
                capture_output=True, text=True, check=False,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        try:
            return (paths.home() / "token").read_text().strip() or None
        except OSError:
            return None

    def _keychain_write(self, token: str) -> bool:
        # `security -i` reads the command from stdin, so the token never shows up in `ps`.
        if not token.replace("_", "").isalnum():
            return False
        command = f"add-generic-password -U -s {KEYCHAIN_SERVICE} -a {KEYCHAIN_ACCOUNT} -w {token}\n"
        result = subprocess.run(["security", "-i"], input=command, capture_output=True, text=True, check=False)
        if result.returncode != 0 or "error" in result.stderr.lower():
            log.warning("keychain write failed, using the token file: %s", result.stderr.strip())
            return False
        return True
