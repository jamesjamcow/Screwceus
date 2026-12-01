"""MCP tools (contract §3). One tool definition, two backings:

- `CoreOps`: in-process, for `/mcp` mounted on the daemon.
- `HttpOps`: proxies to a running daemon's overlay API, for `screwceus-local mcp-stdio` (Claude Desktop).
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import paths
from .core import Core, CoreError

GRAMMAR_HINT = (
    "Rephrase into the command grammar, e.g. 'add 3 m3x12 screws', 'add 2 m3 nuts and 2 m3 washers', "
    "'set m3x12 to 2', 'remove m3 nuts', 'clear', 'undo'."
)

INSTRUCTIONS = (
    "Screwceus tracks the fasteners (screws, nuts, washers, heat-set inserts, standoffs) on bodies in the "
    "Autodesk Fusion design James has open. Commands apply to the single body selected in Fusion. "
    "Call get_context to see the selection, its fastener lines and open issues. " + GRAMMAR_HINT
)


class ToolOps(Protocol):
    async def get_context(self) -> dict: ...
    async def preview_command(self, text: str) -> dict: ...
    async def apply_command(self, text: str) -> dict: ...
    async def undo(self) -> dict: ...
    async def get_bom(self) -> dict: ...
    async def list_issues(self) -> dict: ...
    async def resolve_issue(self, issue_id: str, action: str, token: str | None) -> dict: ...


def build_mcp(ops: ToolOps) -> MCPServer:
    server = MCPServer("screwceus", instructions=INSTRUCTIONS)

    @server.tool()
    async def get_context() -> dict[str, Any]:
        """The current Fusion document, selected body with its fastener lines, issues and project totals."""
        return await ops.get_context()

    @server.tool()
    async def preview_command(text: str) -> dict[str, Any]:
        """Parse a fastener command with the grammar and show what it would do, without changing anything."""
        return await ops.preview_command(text)

    @server.tool()
    async def apply_command(text: str) -> dict[str, Any]:
        """Apply a fastener command to the selected body. Grammar only: on a parse error, rephrase and retry."""
        return await ops.apply_command(text)

    @server.tool()
    async def undo() -> dict[str, Any]:
        """Undo the last fastener change in this document's project."""
        return await ops.undo()

    @server.tool()
    async def get_bom() -> dict[str, Any]:
        """Project fastener totals (live bodies only, quantity × instances)."""
        return await ops.get_bom()

    @server.tool()
    async def list_issues() -> dict[str, Any]:
        """Missing, duplicated and look-alike bodies, each with the actions that resolve it."""
        return await ops.list_issues()

    @server.tool()
    async def resolve_issue(issue_id: str, action: str, token: str | None = None) -> dict[str, Any]:
        """Run one issue action (relink, copy, fresh, retire, dismiss) with the token listed on that action."""
        return await ops.resolve_issue(issue_id, action, token)

    return server


class CoreOps:
    def __init__(self, core: Core) -> None:
        self.core = core

    async def get_context(self) -> dict:
        return (await self.core.context()).model_dump(mode="json")

    async def preview_command(self, text: str) -> dict:
        await self.core.context()  # fresh holes for the selected body
        return self.core.preview(text).model_dump(mode="json")

    async def apply_command(self, text: str) -> dict:
        await self.core.context()
        preview = self.core.preview(text)
        if not preview.ok:
            return {"ok": False, "error": preview.error, "hint": GRAMMAR_HINT}
        result = await self.core.commit(text, preview.model_dump(mode="json")["intent"])
        return result.model_dump(mode="json")

    async def undo(self) -> dict:
        return (await self.core.undo()).model_dump(mode="json")

    async def get_bom(self) -> dict:
        try:
            return await self.core.bom()
        except CoreError as exc:
            raise ToolError(exc.message) from exc

    async def list_issues(self) -> dict:
        ctx = await self.core.context()
        return {"issues": [i.model_dump(mode="json") for i in ctx.issues]}

    async def resolve_issue(self, issue_id: str, action: str, token: str | None) -> dict:
        return (await self.core.issue(issue_id, action, token)).model_dump(mode="json")


class HttpOps:
    """Talks to the daemon over its overlay API with the daemon key."""

    def __init__(self, base_url: str | None = None, key: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base_url = base_url or f"http://{paths.DAEMON_HOST}:{paths.DAEMON_PORT}"
        self._key = key
        self._transport = transport

    async def _call(self, method: str, path: str, json: dict | None = None) -> Any:
        key = self._key or paths.read_key("daemon.key")
        if not key:
            raise ToolError("screwceus-local has never run here (no daemon.key); start it with `screwceus-local serve`")
        async with httpx.AsyncClient(base_url=self._base_url, transport=self._transport, timeout=90) as client:
            try:
                response = await client.request(method, path, json=json, headers={"X-Daemon-Key": key})
            except httpx.TransportError as exc:
                raise ToolError("screwceus-local isn't running; start it with `screwceus-local serve`") from exc
        if response.status_code >= 400:
            try:
                body = response.json()
                error = body.get("detail") or body.get("error") or response.text
            except ValueError:
                error = response.text
            raise ToolError(str(error))
        return response.json()

    async def get_context(self) -> dict:
        return await self._call("GET", "/overlay/context")

    async def preview_command(self, text: str) -> dict:
        await self.get_context()
        return await self._call("POST", "/overlay/preview", {"text": text})

    async def apply_command(self, text: str) -> dict:
        await self.get_context()
        preview = await self._call("POST", "/overlay/preview", {"text": text})
        if not preview.get("ok"):
            return {"ok": False, "error": preview.get("error"), "hint": GRAMMAR_HINT}
        return await self._call("POST", "/overlay/commit", {"text": text, "intent": preview["intent"]})

    async def undo(self) -> dict:
        return await self._call("POST", "/overlay/undo")

    async def get_bom(self) -> dict:
        return await self._call("GET", "/overlay/bom")

    async def list_issues(self) -> dict:
        return {"issues": (await self.get_context()).get("issues", [])}

    async def resolve_issue(self, issue_id: str, action: str, token: str | None) -> dict:
        return await self._call("POST", "/overlay/issue", {"issue_id": issue_id, "action": action, "token": token})
