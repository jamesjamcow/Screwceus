"""Fire-and-forget hints to the daemon (docs/contracts.md, section 1, "Events")."""

from __future__ import annotations

import json
import logging
import threading
import urllib.request
from pathlib import Path

from .keys import read_key

log = logging.getLogger("screwceus.bridge")

# Never route localhost traffic through a configured HTTP proxy.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def send_hint(event: str, key_path: Path, url: str, timeout: float) -> bool:
    """POST ``{"event": event}`` to the daemon. Returns True on a 2xx; never raises."""
    try:
        key = read_key(key_path)
        if key is None:
            return False
        request = urllib.request.Request(
            url,
            data=json.dumps({"event": event}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Daemon-Key": key},
            method="POST",
        )
        with _OPENER.open(request, timeout=timeout) as response:
            return 200 <= response.status < 300
    except Exception as exc:  # noqa: BLE001 - hints are best effort
        log.debug("hint %s not delivered: %s", event, exc)
        return False


def post_hint(event: str, key_path: Path, url: str, timeout: float) -> threading.Thread | None:
    """Send a hint on a background daemon thread. Never raises."""
    try:
        thread = threading.Thread(
            target=send_hint, args=(event, key_path, url, timeout), name="screwceus-hint", daemon=True
        )
        thread.start()
        return thread
    except Exception:  # noqa: BLE001
        return None
