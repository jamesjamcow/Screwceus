"""Localhost HTTP API (docs/contracts.md, section 1). No ``adsk`` import.

``BridgeApp`` does routing, auth and validation and turns every outcome into ``(status, json)``.
``BridgeServer`` wraps it in a ``ThreadingHTTPServer`` on a daemon thread.
Fusion work goes through a dispatcher with ``call(op, payload) -> dict``.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import logging
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Protocol
from urllib.parse import urlsplit

from . import ADDIN_VERSION
from .config import MAX_REQUEST_BYTES
from .errors import BridgeError, MainThreadBusy

log = logging.getLogger("screwceus.bridge")

Response = tuple[int, dict]

_ROUTES: dict[str, str] = {
    "/v1/health": "GET",
    "/v1/selection": "GET",
    "/v1/scan": "GET",
    "/v1/tag": "POST",
}


class Dispatcher(Protocol):
    def call(self, op: str, payload: dict | None = None) -> dict: ...


def _error(status: int, code: str, detail: str | None = None) -> Response:
    body: dict = {"error": code}
    if detail:
        body["detail"] = detail
    return status, body


def validate_tag(body: object) -> dict:
    """Check a ``/v1/tag`` body; returns ``{"token", "anchor"}`` or raises 400."""
    if not isinstance(body, dict):
        raise BridgeError(400, "bad_request", "body must be a JSON object")
    token = body.get("token")
    anchor = body.get("anchor")
    if not isinstance(token, str) or not token.strip():
        raise BridgeError(400, "bad_request", "token must be a non-empty string")
    if not isinstance(anchor, str) or not anchor.strip():
        raise BridgeError(400, "bad_request", "anchor must be a non-empty string")
    anchor = anchor.strip()
    try:
        uuid.UUID(anchor)
    except ValueError:
        raise BridgeError(400, "bad_request", "anchor must be a uuid") from None
    return {"token": token, "anchor": anchor}


class BridgeApp:
    def __init__(self, key: str, dispatcher: Dispatcher) -> None:
        self._key = key.encode("ascii")
        self._dispatcher = dispatcher

    def _authorized(self, headers: dict[str, str]) -> bool:
        supplied = headers.get("x-bridge-key", "")
        return hmac.compare_digest(supplied.strip().encode("utf-8", "replace"), self._key)

    def handle(self, method: str, raw_path: str, headers: dict[str, str], body: bytes | None) -> Response:
        """Route one request. ``headers`` keys must be lowercase."""
        path = urlsplit(raw_path).path.rstrip("/") or "/"
        if path == "/v1/health":
            if method != "GET":
                return _error(405, "method_not_allowed")
            return 200, {"ok": True, "addin_version": ADDIN_VERSION}
        if not self._authorized(headers):
            return _error(401, "unauthorized")
        expected = _ROUTES.get(path)
        if expected is None:
            return _error(404, "unknown_route")
        if method != expected:
            return _error(405, "method_not_allowed")
        try:
            if path == "/v1/selection":
                return 200, self._dispatcher.call("selection", {})
            if path == "/v1/scan":
                return 200, self._dispatcher.call("scan", {})
            # /v1/tag
            try:
                parsed = json.loads(body or b"")
            except (ValueError, UnicodeDecodeError):
                raise BridgeError(400, "bad_request", "body must be JSON") from None
            return 200, self._dispatcher.call("tag", validate_tag(parsed))
        except BridgeError as exc:
            return _error(exc.status, exc.code, exc.detail if exc.status == 400 else None)
        except MainThreadBusy:
            return _error(503, "main_thread_busy")
        except Exception:
            log.exception("unhandled error for %s %s", method, path)
            return _error(500, "internal")


class _Handler(BaseHTTPRequestHandler):
    server_version = "ScrewceusBridge/" + ADDIN_VERSION
    sys_version = ""
    app: BridgeApp  # set on the subclass made by BridgeServer

    def _serve(self) -> None:
        try:
            headers = {k.lower(): v for k, v in self.headers.items()}
            body: bytes | None = None
            if self.command == "POST":
                try:
                    length = int(headers.get("content-length", "0"))
                except ValueError:
                    length = -1
                if length < 0:
                    self._send(*_error(400, "bad_request", "bad Content-Length"))
                    return
                if length > MAX_REQUEST_BYTES:
                    self._send(*_error(413, "too_large"))
                    return
                body = self.rfile.read(length) if length else b""
            self._send(*self.app.handle(self.command, self.path, headers, body))
        except Exception:
            log.exception("request handling failed")
            with contextlib.suppress(Exception):
                self._send(*_error(500, "internal"))

    def _send(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    do_GET = _serve
    do_POST = _serve

    def _not_allowed(self) -> None:
        self._send(*_error(405, "method_not_allowed"))

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _not_allowed

    def log_message(self, format: str, *args: object) -> None:
        log.debug("http %s - " + format, self.address_string(), *args)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True


class BridgeServer:
    """The HTTP server on a background daemon thread."""

    def __init__(self, app: BridgeApp, host: str, port: int) -> None:
        handler = type("BridgeHandler", (_Handler,), {"app": app})
        self._httpd = _Server((host, port), handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.25},
                                        name="screwceus-bridge-http", daemon=True)

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._httpd.server_address[:2]
        return str(host), int(port)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        try:
            if self._thread.is_alive():
                self._httpd.shutdown()
        finally:
            self._httpd.server_close()
            self._thread.join(timeout=2.0)
