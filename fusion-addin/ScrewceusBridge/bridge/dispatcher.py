"""Run operations on Fusion's main thread on behalf of HTTP worker threads.

Fusion only allows API calls from its main thread. An HTTP thread calls ``call(op, payload)``,
which registers a pending request and fires a custom event carrying the request id. Fusion
delivers that event on the main thread, where the event handler calls ``run_pending(id)``.
The HTTP thread waits up to ``timeout`` seconds; if the result is late it raises
``MainThreadBusy`` and the late result is dropped.

This module has no ``adsk`` import: ``fire`` is injected (``app.fireCustomEvent`` in Fusion).
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .errors import MainThreadBusy

log = logging.getLogger("screwceus.bridge")

Op = Callable[[dict], dict]


@dataclass
class _Pending:
    op: str
    payload: dict
    done: threading.Event = field(default_factory=threading.Event)
    claimed: bool = False
    result: dict | None = None
    error: BaseException | None = None


class MainThreadDispatcher:
    def __init__(
        self,
        fire: Callable[[str], Any],
        ops: dict[str, Op],
        timeout: float = 2.0,
        op_timeouts: dict[str, float] | None = None,
    ) -> None:
        self._fire = fire
        self._ops = dict(ops)
        self._timeout = timeout
        self._op_timeouts = dict(op_timeouts or {})
        self._lock = threading.Lock()
        self._pending: dict[str, _Pending] = {}
        self._closed = False

    # HTTP thread side -------------------------------------------------------------------------

    def call(self, op: str, payload: dict | None = None) -> dict:
        if op not in self._ops:
            raise KeyError(op)
        request_id = uuid.uuid4().hex
        pending = _Pending(op=op, payload=payload or {})
        with self._lock:
            if self._closed:
                raise MainThreadBusy("dispatcher closed")
            self._pending[request_id] = pending
        try:
            fired = self._fire(request_id)
        except Exception:
            log.exception("firing custom event failed")
            fired = False
        if fired is False:
            self._drop(request_id)
            raise MainThreadBusy("custom event not fired")
        finished = pending.done.wait(self._op_timeouts.get(op, self._timeout))
        self._drop(request_id)
        if pending.error is not None:
            raise pending.error
        if not finished or pending.result is None:  # timed out, or released by close()
            raise MainThreadBusy("main thread did not answer in time")
        return pending.result

    def _drop(self, request_id: str) -> None:
        with self._lock:
            self._pending.pop(request_id, None)

    # Main thread side -------------------------------------------------------------------------

    def run_pending(self, request_id: str) -> None:
        """Run one pending request. Called on the main thread from the custom event handler."""
        with self._lock:
            pending = self._pending.get(request_id)
            if pending is None or pending.claimed:
                return  # timed out already, or a duplicate event
            pending.claimed = True
        result: dict | None = None
        error: BaseException | None = None
        try:
            result = self._ops[pending.op](pending.payload)
        except BaseException as exc:  # noqa: BLE001 - every failure goes back to the HTTP thread
            error = exc
        with self._lock:
            if request_id not in self._pending:
                log.info("dropping late result for %s (%s)", pending.op, request_id)
                return
            pending.result = result
            pending.error = error
            pending.done.set()

    def close(self) -> None:
        """Release every waiting HTTP thread; later calls fail with ``MainThreadBusy``."""
        with self._lock:
            self._closed = True
            waiting = list(self._pending.values())
            self._pending.clear()
        for pending in waiting:
            pending.done.set()
