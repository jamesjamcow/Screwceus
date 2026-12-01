"""Queued `POST /v1/commands` payloads, kept until the API accepts or definitively rejects them.

Each row keeps the payload's original `capture_id`, so a retry after a lost response is idempotent.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from .paths import touch_private

_SCHEMA = """
CREATE TABLE IF NOT EXISTS commands (
    capture_id TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    created_at REAL NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    state      TEXT NOT NULL DEFAULT 'pending',   -- pending | failed
    last_error TEXT
)
"""


class Outbox:
    def __init__(self, path: Path) -> None:
        self.path = path
        touch_private(path)
        with self._connect() as db:
            db.execute(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    def add(self, payload: dict) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO commands (capture_id, payload, created_at) VALUES (?, ?, ?)",
                (payload["capture_id"], json.dumps(payload), time.time()),
            )

    def pending(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT payload FROM commands WHERE state = 'pending' ORDER BY created_at").fetchall()
        return [json.loads(row[0]) for row in rows]

    def pending_count(self) -> int:
        with self._connect() as db:
            return db.execute("SELECT COUNT(*) FROM commands WHERE state = 'pending'").fetchone()[0]

    def sent(self, capture_id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM commands WHERE capture_id = ?", (capture_id,))

    def attempt_failed(self, capture_id: str, error: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE commands SET attempts = attempts + 1, last_error = ? WHERE capture_id = ?", (error, capture_id)
            )

    def rejected(self, capture_id: str, error: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE commands SET state = 'failed', attempts = attempts + 1, last_error = ? WHERE capture_id = ?",
                (error, capture_id),
            )

    def failed(self) -> list[tuple[str, str]]:
        with self._connect() as db:
            return db.execute("SELECT capture_id, last_error FROM commands WHERE state = 'failed'").fetchall()
