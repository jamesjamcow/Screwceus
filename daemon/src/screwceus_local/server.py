"""FastAPI app: the overlay API and the MCP server (Streamable HTTP at /mcp), both behind X-Daemon-Key."""

from __future__ import annotations

import contextlib
import hmac
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.types import ASGIApp, Receive, Scope, Send

from .core import Core, CoreError
from .models import ActionResult, OverlayContext, Preview
from .tools import CoreOps, build_mcp

OPEN_PATHS = frozenset({"/healthz"})


class DaemonKeyMiddleware:
    """Pure ASGI (no BaseHTTPMiddleware) so MCP's streamed responses pass through untouched."""

    def __init__(self, app: ASGIApp, key: str) -> None:
        self.app = app
        self.key = key.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and scope["path"] not in OPEN_PATHS:
            provided = next((v for k, v in scope.get("headers", []) if k == b"x-daemon-key"), b"")
            if not hmac.compare_digest(provided, self.key):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await JSONResponse({"detail": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class TextIn(BaseModel):
    text: str


class CommitIn(BaseModel):
    text: str = ""
    intent: dict[str, Any] | None = None
    anchor: str | None = None  # refuse unless the selected body still carries this anchor


class IssueIn(BaseModel):
    issue_id: str
    action: str
    token: str | None = None


class HintIn(BaseModel):
    event: str


def create_app(core: Core, daemon_key: str) -> FastAPI:
    mcp = build_mcp(CoreOps(core))
    # Stateless + JSON responses: every tool call is independent and nothing streams, so the daemon keeps no
    # MCP session state. Host/Origin checks (DNS-rebinding protection) stay on for 127.0.0.1/localhost.
    mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp.session_manager.run():
            await core.start()
            try:
                yield
            finally:
                await core.stop()

    app = FastAPI(title="screwceus-local", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(DaemonKeyMiddleware, key=daemon_key)
    app.state.core = core

    @app.exception_handler(CoreError)
    async def _core_error(_: Request, exc: CoreError) -> JSONResponse:
        return JSONResponse({"detail": exc.message}, status_code=exc.status)

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True}

    @app.get("/overlay/context", response_model=OverlayContext)
    async def context(cached: bool = False) -> OverlayContext:
        return await core.context(cached=cached)

    @app.post("/overlay/preview", response_model=Preview)
    async def preview(body: TextIn) -> Preview:
        return core.preview(body.text)

    @app.post("/overlay/ask-claude", response_model=Preview)
    async def ask_claude(body: TextIn) -> Preview:
        return await core.ask_claude(body.text)

    @app.post("/overlay/commit", response_model=ActionResult)
    async def commit(body: CommitIn) -> ActionResult:
        return await core.commit(body.text, body.intent, expected_anchor=body.anchor)

    @app.post("/overlay/undo", response_model=ActionResult)
    async def undo() -> ActionResult:
        return await core.undo()

    @app.post("/overlay/issue", response_model=ActionResult)
    async def issue(body: IssueIn) -> ActionResult:
        return await core.issue(body.issue_id, body.action, body.token)

    @app.get("/overlay/bom")
    async def bom() -> dict:
        return await core.bom()

    @app.post("/overlay/login")
    async def login() -> dict:
        return await core.login()

    @app.post("/internal/hint", status_code=204)
    async def hint(body: HintIn) -> Response:
        core.hint(body.event)
        return Response(status_code=204)

    # The MCP endpoint is a plain ASGI route; it sits behind the same key middleware.
    app.router.routes.extend(mcp_app.routes)
    return app
