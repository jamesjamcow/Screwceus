"""Fixed ports, paths and names shared by the bridge modules (docs/contracts.md, "Local files" and section 1)."""

from __future__ import annotations

from pathlib import Path

BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 47821
DAEMON_HINT_URL = "http://127.0.0.1:47820/internal/hint"

ATTRIBUTE_GROUP = "screwceus"
ATTRIBUTE_NAME = "anchor"

CUSTOM_EVENT_ID = "com.screwceus.bridge.dispatch"

MAIN_THREAD_TIMEOUT_S = 2.0
SCAN_TIMEOUT_S = 8.0  # full-design scans read every body; the first one on a big design can take seconds
HINT_TIMEOUT_S = 1.5
MAX_SELECTED_BODIES = 16
MAX_REQUEST_BYTES = 64 * 1024


def app_support_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "Screwceus"


def bridge_key_path() -> Path:
    return app_support_dir() / "bridge.key"


def daemon_key_path() -> Path:
    return app_support_dir() / "daemon.key"


def log_path() -> Path:
    return app_support_dir() / "bridge.log"
