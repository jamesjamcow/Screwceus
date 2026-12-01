"""Local files (contract "Local files"): app-support dir 0700, every file 0600.

`SCREWCEUS_HOME` overrides the directory (tests, or running two daemons side by side).
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

DEFAULT_API_BASE_URL = "http://localhost:8000"
DAEMON_HOST = "127.0.0.1"
DAEMON_PORT = 47820
BRIDGE_URL = "http://127.0.0.1:47821"
LAUNCH_AGENT_LABEL = "com.screwceus.local"


def home() -> Path:
    override = os.environ.get("SCREWCEUS_HOME")
    path = Path(override) if override else Path.home() / "Library" / "Application Support" / "Screwceus"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def write_private(path: Path, text: str) -> None:
    """Write a file with mode 0600, replacing it atomically."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def touch_private(path: Path) -> None:
    if not path.exists():
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    os.chmod(path, 0o600)


def read_key(name: str) -> str | None:
    try:
        value = (home() / name).read_text().strip()
    except OSError:
        return None
    return value or None


def bridge_key() -> str | None:
    """Written by the Fusion add-in. Re-read on every request: the add-in may create it later."""
    return read_key("bridge.key")


def ensure_daemon_key() -> str:
    existing = read_key("daemon.key")
    if existing:
        return existing
    key = secrets.token_hex(16)
    write_private(home() / "daemon.key", key + "\n")
    return key


def load_config() -> dict:
    path = home() / "config.json"
    try:
        config = json.loads(path.read_text())
    except (OSError, ValueError):
        config = {}
    if "api_base_url" not in config:
        config["api_base_url"] = DEFAULT_API_BASE_URL
        write_private(path, json.dumps(config, indent=2) + "\n")
    return config


def api_base_url() -> str:
    return str(load_config()["api_base_url"]).rstrip("/")
