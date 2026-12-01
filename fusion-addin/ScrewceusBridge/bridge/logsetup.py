"""Size-capped log file in the Screwceus app-support directory (0600, like every local file)."""

from __future__ import annotations

import contextlib
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .keys import ensure_private_dir

LOGGER_NAME = "screwceus.bridge"
MAX_BYTES = 1_000_000
BACKUPS = 2


class _PrivateRotatingFileHandler(RotatingFileHandler):
    """Creates the log file (and each rotated file) with mode 0600."""

    def _open(self):  # type: ignore[override]
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        return os.fdopen(fd, "a", encoding=self.encoding or "utf-8")


def setup_logging(path: Path, level: int = logging.INFO) -> logging.Logger:
    """Attach a rotating file handler to the bridge logger, replacing any earlier one."""
    logger = logging.getLogger(LOGGER_NAME)
    teardown_logging()
    logger.setLevel(level)
    logger.propagate = False
    try:
        ensure_private_dir(path.parent)
        handler = _PrivateRotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
    except OSError:
        return logger  # logging is best effort; never fail add-in start-up over it
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(threadName)s %(message)s"))
    logger.addHandler(handler)
    return logger


def teardown_logging() -> None:
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        with contextlib.suppress(Exception):
            handler.close()
