"""Client for the Fusion add-in bridge (contract §1)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

import httpx

from . import paths
from .models import BodyFacts, Scan, Selection


class FusionUnavailable(Exception):
    """Fusion is closed, the add-in is not running, or its main thread is busy."""

    def __init__(self, status: Literal["unavailable", "busy"], message: str) -> None:
        super().__init__(message)
        self.status = status


class BridgeError(Exception):
    """The bridge answered with a 4xx, e.g. 404 not_found or 409 external."""

    def __init__(self, status_code: int, error: str) -> None:
        super().__init__(f"{status_code} {error}")
        self.status_code = status_code
        self.error = error


class BridgeClient:
    def __init__(
        self,
        base_url: str = paths.BRIDGE_URL,
        key_provider: Callable[[], str | None] = paths.bridge_key,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 2.5,
    ) -> None:
        self._key_provider = key_provider
        self._client = httpx.AsyncClient(base_url=base_url, transport=transport, timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def selection(self) -> Selection:
        return Selection.model_validate(await self._request("GET", "/v1/selection"))

    async def scan(self) -> Scan:
        # The add-in waits up to 8 s on Fusion's main thread for a full scan.
        return Scan.model_validate(await self._request("GET", "/v1/scan", timeout=9.0))

    async def tag(self, token: str, anchor: str) -> BodyFacts:
        data = await self._request("POST", "/v1/tag", json={"token": token, "anchor": anchor})
        return BodyFacts.model_validate(data["body"])

    async def _request(
        self, method: str, path: str, json: dict | None = None, timeout: float | None = None
    ) -> dict:
        key = self._key_provider()
        if not key:
            raise FusionUnavailable("unavailable", "Fusion add-in hasn't started (no bridge.key)")
        try:
            response = await self._client.request(
                method,
                path,
                json=json,
                headers={"X-Bridge-Key": key},
                timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
            )
        except httpx.TimeoutException as exc:
            raise FusionUnavailable("busy", "Fusion isn't responding") from exc
        except httpx.TransportError as exc:
            raise FusionUnavailable("unavailable", "Fusion isn't running") from exc
        if response.status_code == 503:
            raise FusionUnavailable("busy", "Fusion is busy")
        if response.status_code == 401:
            raise FusionUnavailable("unavailable", "Fusion add-in rejected the bridge key")
        if response.status_code >= 400:
            try:
                error = response.json().get("error", response.text)
            except ValueError:
                error = response.text
            if response.status_code >= 500:
                raise FusionUnavailable("unavailable", f"Fusion add-in error: {error}")
            raise BridgeError(response.status_code, str(error))
        return response.json()
