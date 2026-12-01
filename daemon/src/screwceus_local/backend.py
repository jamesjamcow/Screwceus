"""Client for the Screwceus API (contract §2)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx

from .models import BodyOut, CommandResult, ProjectOut


class BackendOffline(Exception):
    """Network failure, timeout or 5xx: worth retrying later."""


class BackendUnauthenticated(Exception):
    """No token, or the API answered 401."""


class BackendError(Exception):
    """A 4xx other than 401: retrying will not help."""

    def __init__(self, status_code: int, detail: str, body: Any = None) -> None:
        super().__init__(f"{status_code} {detail}")
        self.status_code = status_code
        self.detail = detail
        self.body = body


DEFAULT_TIMEOUT = httpx.Timeout(5.0, connect=2.0)


class BackendClient:
    def __init__(
        self,
        base_url: str,
        token_provider: Callable[[], str | None],
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
    ) -> None:
        self._token_provider = token_provider
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), transport=transport, timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    # ---- authenticated routes ----

    async def me(self) -> dict:
        return await self._request("GET", "/v1/me")

    async def resolve_document(self, document: dict) -> ProjectOut:
        data = await self._request("POST", "/v1/documents/resolve", json=document)
        return ProjectOut.model_validate(data["project"])

    async def document_bodies(self, cad_system: str, document_id: str) -> tuple[ProjectOut | None, list[BodyOut]]:
        path = f"/v1/documents/{quote(cad_system, safe='')}/{quote(document_id, safe='')}/bodies"
        data = await self._request("GET", path)
        project = ProjectOut.model_validate(data["project"]) if data.get("project") else None
        return project, [BodyOut.model_validate(b) for b in data.get("bodies", [])]

    async def command(self, payload: dict) -> CommandResult:
        return CommandResult.model_validate(await self._request("POST", "/v1/commands", json=payload))

    async def reconcile(self, payload: dict) -> dict:
        return await self._request("POST", "/v1/reconcile", json=payload)

    async def copy_body(self, document: dict, from_anchor: str, to: dict) -> BodyOut:
        payload = {"document": document, "from_anchor": from_anchor, "to": to}
        return BodyOut.model_validate(await self._request("POST", "/v1/bodies/copy", json=payload))

    async def retire(self, anchor: str) -> BodyOut:
        return BodyOut.model_validate(await self._request("POST", f"/v1/bodies/{quote(anchor, safe='')}/retire"))

    async def bom(self, project_id: int) -> dict:
        return await self._request("GET", f"/v1/projects/{project_id}/bom")

    # ---- device flow (no auth) ----

    async def device_code(self, client_name: str) -> dict:
        return await self._request("POST", "/v1/device/code", json={"client_name": client_name}, auth=False)

    async def device_token(self, device_code: str) -> dict:
        """The token response, or raises BackendError whose `detail` is e.g. 'authorization_pending'."""
        return await self._request("POST", "/v1/device/token", json={"device_code": device_code}, auth=False)

    async def _request(self, method: str, path: str, json: dict | None = None, auth: bool = True) -> Any:
        headers = {}
        if auth:
            token = self._token_provider()
            if not token:
                raise BackendUnauthenticated("not signed in")
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = await self._client.request(method, path, json=json, headers=headers)
        except httpx.TransportError as exc:
            raise BackendOffline(str(exc) or type(exc).__name__) from exc
        if response.status_code >= 500:
            raise BackendOffline(f"{response.status_code} from the API")
        if response.status_code == 401:
            raise BackendUnauthenticated("token rejected")
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = response.text
            raise BackendError(response.status_code, _detail(body), body)
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()


def _detail(body: Any) -> str:
    if isinstance(body, dict):
        for key in ("error", "detail", "message"):
            value = body.get(key)
            if isinstance(value, str):
                return value
            if value is not None:
                return str(value)
    return str(body)
