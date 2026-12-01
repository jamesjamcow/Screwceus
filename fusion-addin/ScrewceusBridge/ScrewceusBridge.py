"""Screwceus bridge: a Fusion add-in that serves selection and body facts on 127.0.0.1:47821.

See docs/contracts.md, section 1, and fusion-addin/README.md.
"""

import logging

from .bridge import addin

_log = logging.getLogger("screwceus.bridge")


def run(context):
    try:
        addin.start()
    except Exception:  # noqa: BLE001 - never raise into Fusion UI
        _log.exception("run failed")


def stop(context):
    try:
        addin.stop()
    except Exception:  # noqa: BLE001
        _log.exception("stop failed")
