"""FastAPI app. Routes are thin: they authenticate, then call `ledger` or `device`."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from sqlmodel import Session

from . import device, ledger
from .auth import ClerkContext, CurrentContext, list_tokens, revoke_token
from .config import Settings, get_settings
from .db import get_session
from .models import iso
from .schemas import (
    BodyOut,
    BomOut,
    CommandIn,
    CommandResult,
    CopyIn,
    DeviceApproveIn,
    DeviceCodeIn,
    DeviceCodeOut,
    DeviceTokenIn,
    DeviceTokenOut,
    DocumentBodiesOut,
    DocumentRef,
    MeOut,
    ProjectOut,
    ReconcileIn,
    ReconcileOut,
    ResolveOut,
    TokenOut,
)

app = FastAPI(title="Screwceus API", version="0.1.0")

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@app.exception_handler(ledger.LedgerError)
@app.exception_handler(device.DeviceError)
def _domain_error(_: Request, exc: ledger.LedgerError | device.DeviceError) -> JSONResponse:
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    return {"ok": True}


@app.get("/v1/me", response_model=MeOut)
def me(ctx: CurrentContext) -> MeOut:
    return MeOut(user_id=ctx.user_id, organization_id=ctx.organization_id, auth=ctx.auth)


@app.post("/v1/documents/resolve", response_model=ResolveOut)
def resolve_document(doc: DocumentRef, ctx: CurrentContext, session: SessionDep) -> ResolveOut:
    return ledger.resolve_document(session, ctx, doc)


@app.get("/v1/documents/{cad_system}/{document_id:path}/bodies", response_model=DocumentBodiesOut)
def document_bodies(cad_system: str, document_id: str, ctx: CurrentContext, session: SessionDep) -> DocumentBodiesOut:
    return ledger.list_document_bodies(session, ctx, cad_system, document_id)


@app.post("/v1/commands", response_model=CommandResult)
def command(cmd: CommandIn, ctx: CurrentContext, session: SessionDep) -> CommandResult:
    return ledger.apply_command(session, ctx, cmd)


@app.post("/v1/captures/{capture_id}/undo", response_model=CommandResult)
def undo_capture(capture_id: UUID, ctx: CurrentContext, session: SessionDep) -> CommandResult:
    return ledger.undo_capture(session, ctx, str(capture_id))


@app.post("/v1/reconcile", response_model=ReconcileOut)
def reconcile(req: ReconcileIn, ctx: CurrentContext, session: SessionDep) -> ReconcileOut:
    return ledger.reconcile(session, ctx, req)


@app.post("/v1/bodies/copy", response_model=BodyOut)
def copy_body(req: CopyIn, ctx: CurrentContext, session: SessionDep) -> BodyOut:
    return ledger.copy_body(session, ctx, req)


@app.post("/v1/bodies/{anchor}/retire", response_model=BodyOut)
def retire_body(anchor: str, ctx: CurrentContext, session: SessionDep) -> BodyOut:
    return ledger.set_body_status(session, ctx, anchor, "retired")


@app.post("/v1/bodies/{anchor}/restore", response_model=BodyOut)
def restore_body(anchor: str, ctx: CurrentContext, session: SessionDep) -> BodyOut:
    return ledger.set_body_status(session, ctx, anchor, "live")


@app.get("/v1/projects", response_model=list[ProjectOut])
def projects(ctx: CurrentContext, session: SessionDep) -> list[ProjectOut]:
    return ledger.list_projects(session, ctx)


@app.get("/v1/projects/{project_id}/bom", response_model=BomOut)
def project_bom(project_id: int, ctx: CurrentContext, session: SessionDep) -> BomOut:
    return ledger.bom(session, ctx, project_id)


# --- device flow and tokens ----------------------------------------------------------------------


@app.post("/v1/device/code", response_model=DeviceCodeOut)
def device_code(req: DeviceCodeIn, session: SessionDep, settings: SettingsDep) -> DeviceCodeOut:
    return device.start(session, settings, req.client_name)


@app.get("/connect", response_class=HTMLResponse)
def connect(settings: SettingsDep) -> HTMLResponse:
    status, page = device.connect_page(settings)
    return HTMLResponse(page, status_code=status, headers={"Cache-Control": "no-store"})


@app.post("/v1/device/approve")
def device_approve(req: DeviceApproveIn, ctx: ClerkContext, session: SessionDep) -> dict[str, object]:
    return device.approve(session, ctx, req.user_code)


@app.post("/v1/device/token", response_model=DeviceTokenOut,
          responses={400: {"description": '{"error": "authorization_pending" | "expired_token" | "invalid_grant"}'}})
def device_token(req: DeviceTokenIn, session: SessionDep) -> DeviceTokenOut | JSONResponse:
    outcome = device.exchange(session, req.device_code)
    if outcome.startswith("scw_pat_"):
        return DeviceTokenOut(access_token=outcome)
    return JSONResponse({"error": outcome}, status_code=400)


@app.get("/v1/tokens", response_model=list[TokenOut])
def tokens(ctx: CurrentContext, session: SessionDep) -> list[TokenOut]:
    return [
        TokenOut(id=t.id or 0, name=t.name, prefix=t.prefix, created_at=iso(t.created_at) or "",
                 last_used_at=iso(t.last_used_at), revoked_at=iso(t.revoked_at))
        for t in list_tokens(session, ctx.user_id, ctx.organization_id)
    ]


@app.delete("/v1/tokens/{token_id}", status_code=204)
def delete_token(token_id: int, ctx: CurrentContext, session: SessionDep) -> Response:
    if not revoke_token(session, token_id, ctx):
        raise HTTPException(404, "token not found")
    return Response(status_code=204)
