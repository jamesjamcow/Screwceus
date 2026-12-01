"""Errors that map to JSON HTTP responses."""

from __future__ import annotations


class BridgeError(Exception):
    """An expected failure that becomes ``{"error": code}`` with the given HTTP status."""

    def __init__(self, status: int, code: str, detail: str | None = None) -> None:
        super().__init__(detail or code)
        self.status = status
        self.code = code
        self.detail = detail


def not_found(detail: str | None = None) -> BridgeError:
    return BridgeError(404, "not_found", detail)


def external(detail: str | None = None) -> BridgeError:
    return BridgeError(409, "external", detail)


def no_design(detail: str | None = None) -> BridgeError:
    return BridgeError(409, "no_design", detail)


class MainThreadBusy(Exception):
    """The main thread did not run the request in time (or the dispatcher is shut down)."""
