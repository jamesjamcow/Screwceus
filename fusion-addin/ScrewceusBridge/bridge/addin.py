"""Add-in lifecycle: wire the key file, custom event, HTTP server and document events.

Called from ``ScrewceusBridge.run`` / ``stop``. Nothing here may raise into Fusion: failures
are logged to ``~/Library/Application Support/Screwceus/bridge.log``.
"""

from __future__ import annotations

import contextlib
import logging

import adsk.core

from . import ADDIN_VERSION, config, fusion_facts
from .dispatcher import MainThreadDispatcher
from .hints import post_hint
from .keys import load_or_create_key
from .logsetup import setup_logging, teardown_logging
from .server import BridgeApp, BridgeServer

log = logging.getLogger("screwceus.bridge")


class _DispatchHandler(adsk.core.CustomEventHandler):
    def __init__(self, dispatcher: MainThreadDispatcher) -> None:
        super().__init__()
        self._dispatcher = dispatcher

    def notify(self, args: adsk.core.CustomEventArgs) -> None:
        try:
            event_args = adsk.core.CustomEventArgs.cast(args)
            self._dispatcher.run_pending(event_args.additionalInfo)
        except Exception:
            log.exception("dispatch handler failed")


class _HintHandler(adsk.core.DocumentEventHandler):
    def __init__(self, event: str) -> None:
        super().__init__()
        self._event = event

    def notify(self, args: adsk.core.DocumentEventArgs) -> None:
        with contextlib.suppress(Exception):
            post_hint(self._event, config.daemon_key_path(), config.DAEMON_HINT_URL, config.HINT_TIMEOUT_S)


class _Runtime:
    """Everything that must be kept referenced while the add-in runs, and torn down in stop()."""

    def __init__(self) -> None:
        self.app: adsk.core.Application | None = None
        self.custom_event: adsk.core.CustomEvent | None = None
        self.dispatch_handler: _DispatchHandler | None = None
        self.dispatcher: MainThreadDispatcher | None = None
        self.server: BridgeServer | None = None
        self.doc_handlers: list[tuple[adsk.core.DocumentEvent, _HintHandler]] = []


_runtime: _Runtime | None = None


def start() -> None:
    global _runtime
    stop()
    setup_logging(config.log_path())
    runtime = _Runtime()
    _runtime = runtime
    try:
        key = load_or_create_key(config.bridge_key_path())
        app = adsk.core.Application.get()
        runtime.app = app

        with contextlib.suppress(Exception):  # a previous run that crashed may have left the id registered
            app.unregisterCustomEvent(config.CUSTOM_EVENT_ID)
        custom_event = app.registerCustomEvent(config.CUSTOM_EVENT_ID)
        if custom_event is None:
            raise RuntimeError("registerCustomEvent returned None")
        runtime.custom_event = custom_event

        def fire(request_id: str) -> bool:
            return app.fireCustomEvent(config.CUSTOM_EVENT_ID, request_id)

        dispatcher = MainThreadDispatcher(
            fire,
            fusion_facts.OPS,
            timeout=config.MAIN_THREAD_TIMEOUT_S,
            op_timeouts={"scan": config.SCAN_TIMEOUT_S},
        )
        runtime.dispatcher = dispatcher
        handler = _DispatchHandler(dispatcher)
        custom_event.add(handler)
        runtime.dispatch_handler = handler

        for event, name in ((app.documentSaved, "saved"), (app.documentActivated, "activated")):
            hint_handler = _HintHandler(name)
            event.add(hint_handler)
            runtime.doc_handlers.append((event, hint_handler))

        server = BridgeServer(BridgeApp(key, dispatcher), config.BRIDGE_HOST, config.BRIDGE_PORT)
        server.start()
        runtime.server = server
        log.info("Screwceus bridge %s listening on %s:%d", ADDIN_VERSION, *server.address)
    except Exception:
        log.exception("Screwceus bridge failed to start")
        _teardown(runtime, keep_log=True)


def stop() -> None:
    global _runtime
    runtime, _runtime = _runtime, None
    if runtime is not None:
        _teardown(runtime, keep_log=False)


def _teardown(runtime: _Runtime, keep_log: bool) -> None:
    if runtime.dispatcher is not None:
        runtime.dispatcher.close()  # release HTTP threads waiting on the main thread
    if runtime.server is not None:
        try:
            runtime.server.stop()
        except Exception:
            log.exception("stopping HTTP server failed")
        runtime.server = None
    for event, handler in runtime.doc_handlers:
        with contextlib.suppress(Exception):
            event.remove(handler)
    runtime.doc_handlers.clear()
    if runtime.custom_event is not None and runtime.dispatch_handler is not None:
        with contextlib.suppress(Exception):
            runtime.custom_event.remove(runtime.dispatch_handler)
    if runtime.app is not None and runtime.custom_event is not None:
        with contextlib.suppress(Exception):
            runtime.app.unregisterCustomEvent(config.CUSTOM_EVENT_ID)
    runtime.custom_event = None
    runtime.dispatch_handler = None
    if not keep_log:
        log.info("Screwceus bridge stopped")
        teardown_logging()
