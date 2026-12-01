"""The fastener ledger: every rule about projects, tracked bodies, fastener lines and captures.

Routes call these functions and translate `LedgerError` to HTTP; nothing here knows about FastAPI.
All reads and writes are scoped to the caller's organization. Functions that change data commit
their own transaction, so a capture row and the ledger changes it caused land together or not at all.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter
from screwceus_fasteners import (
    AddOp,
    ClearOp,
    FastenerSpec,
    Intent,
    RemoveOp,
    SetOp,
    UndoOp,
    describe,
    is_complete,
)
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from .auth import Context
from .models import Capture, DocumentBinding, FastenerLine, LedgerProject, TrackedBody, iso, utcnow
from .schemas import (
    BodyIn,
    BodyOut,
    BomBody,
    BomLine,
    BomOut,
    CommandIn,
    CommandResult,
    CopyIn,
    DocumentBodiesOut,
    DocumentRef,
    LineOut,
    ProjectOut,
    ReconcileIn,
    ReconcileOut,
    ResolveOut,
)

INTENT = TypeAdapter(Intent)


class LedgerError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# --- projects ------------------------------------------------------------------------------------


def project_out(project: LedgerProject) -> ProjectOut:
    assert project.id is not None
    return ProjectOut(id=project.id, name=project.name)


def find_project(session: Session, org: str, cad_system: str, document_id: str) -> LedgerProject | None:
    binding = session.exec(
        select(DocumentBinding).where(
            DocumentBinding.organization_id == org,
            DocumentBinding.cad_system == cad_system,
            DocumentBinding.document_id == document_id,
        )
    ).first()
    return session.get(LedgerProject, binding.project_id) if binding else None


def _resolve_project(session: Session, ctx: Context, doc: DocumentRef) -> tuple[LedgerProject, bool]:
    """The project bound to `doc`, creating project and binding on first sight. Does not commit."""
    project = find_project(session, ctx.organization_id, doc.cad_system, doc.document_id)
    if project is not None:
        return project, False
    project = LedgerProject(organization_id=ctx.organization_id, name=doc.name or doc.document_id,
                            created_by=ctx.user_id)
    session.add(project)
    session.flush()
    session.add(DocumentBinding(organization_id=ctx.organization_id, cad_system=doc.cad_system,
                                document_id=doc.document_id, project_id=project.id))
    session.flush()
    return project, True


def resolve_document(session: Session, ctx: Context, doc: DocumentRef) -> ResolveOut:
    for attempt in (0, 1):
        try:
            project, created = _resolve_project(session, ctx, doc)
            session.commit()
            return ResolveOut(project=project_out(project), created=created)
        except IntegrityError:
            # A concurrent request bound the same document first; the retry finds its binding.
            session.rollback()
            if attempt:
                raise
    raise AssertionError("unreachable")


def list_projects(session: Session, ctx: Context) -> list[ProjectOut]:
    rows = session.exec(
        select(LedgerProject).where(LedgerProject.organization_id == ctx.organization_id).order_by(LedgerProject.id)
    )
    return [project_out(p) for p in rows]


# --- bodies --------------------------------------------------------------------------------------


def _label(body: TrackedBody) -> str:
    return body.component_name or body.name or body.anchor


def _lines_by_body(session: Session, body_ids: Iterable[int]) -> dict[int, list[FastenerLine]]:
    ids = list(body_ids)
    grouped: dict[int, list[FastenerLine]] = {i: [] for i in ids}
    if ids:
        rows = session.exec(
            select(FastenerLine).where(col(FastenerLine.body_id).in_(ids)).order_by(FastenerLine.spec_key)
        )
        for line in rows:
            grouped[line.body_id].append(line)
    return grouped


def _line_out(line: FastenerLine) -> LineOut:
    spec = FastenerSpec.model_validate(line.spec)
    return LineOut(spec_key=line.spec_key, spec=spec, label=spec.label, quantity=line.quantity,
                   basis_holes=line.basis_holes, updated_at=iso(line.updated_at) or "")


def bodies_out(session: Session, bodies: list[TrackedBody]) -> list[BodyOut]:
    lines = _lines_by_body(session, (b.id for b in bodies if b.id is not None))
    return [
        BodyOut(anchor=b.anchor, name=b.name, component_name=b.component_name, status=b.status,  # type: ignore[arg-type]
                instance_count=b.instance_count, fingerprint=b.fingerprint,  # type: ignore[arg-type]
                lines=[_line_out(line) for line in lines.get(b.id or 0, [])], last_seen_at=iso(b.last_seen_at))
        for b in bodies
    ]


def body_out(session: Session, body: TrackedBody) -> BodyOut:
    return bodies_out(session, [body])[0]


def _get_body(session: Session, org: str, anchor: str, lock: bool = False) -> TrackedBody | None:
    query = select(TrackedBody).where(TrackedBody.organization_id == org, TrackedBody.anchor == anchor)
    if lock:
        query = query.with_for_update()
    return session.exec(query).first()


def _document_bodies(session: Session, org: str, cad_system: str, document_id: str,
                     lock: bool = False) -> list[TrackedBody]:
    query = select(TrackedBody).where(
        TrackedBody.organization_id == org,
        TrackedBody.cad_system == cad_system,
        TrackedBody.document_id == document_id,
    ).order_by(TrackedBody.id)
    if lock:
        query = query.with_for_update()
    return list(session.exec(query))


def list_document_bodies(session: Session, ctx: Context, cad_system: str, document_id: str) -> DocumentBodiesOut:
    project = find_project(session, ctx.organization_id, cad_system, document_id)
    bodies = [b for b in _document_bodies(session, ctx.organization_id, cad_system, document_id)
              if b.status != "retired"]
    return DocumentBodiesOut(project=project_out(project) if project else None, bodies=bodies_out(session, bodies))


def _apply_facts(body: TrackedBody, facts: BodyIn, now: datetime) -> None:
    body.name = facts.name
    body.component_name = facts.component_name
    body.instance_count = facts.instance_count
    if facts.fingerprint is not None:
        body.fingerprint = facts.fingerprint.model_dump(mode="json")
    body.last_seen_at = now
    body.updated_at = now


def _upsert_body(session: Session, ctx: Context, doc: DocumentRef, project: LedgerProject,
                 facts: BodyIn, now: datetime) -> TrackedBody:
    body = _get_body(session, ctx.organization_id, facts.anchor, lock=True)
    if body is None:
        body = TrackedBody(organization_id=ctx.organization_id, project_id=project.id, cad_system=doc.cad_system,
                           document_id=doc.document_id, anchor=facts.anchor, created_at=now)
    elif (body.cad_system, body.document_id) != (doc.cad_system, doc.document_id):
        raise LedgerError(409, "this body is tracked under another document")
    _apply_facts(body, facts, now)
    body.status = "live"
    session.add(body)
    session.flush()
    return body


def set_body_status(session: Session, ctx: Context, anchor: str, status: str) -> BodyOut:
    """Retire (`retired`) or restore (`live`) a tracked body."""
    body = _get_body(session, ctx.organization_id, anchor, lock=True)
    if body is None:
        raise LedgerError(404, "body not tracked")
    if body.status != status:
        body.status = status
        body.updated_at = utcnow()
        session.add(body)
        session.commit()
    return body_out(session, body)


def copy_body(session: Session, ctx: Context, req: CopyIn) -> BodyOut:
    """Track `req.to` as a new body carrying the source body's lines, basis included."""
    source = _get_body(session, ctx.organization_id, req.from_anchor)
    if source is None:
        raise LedgerError(404, "source body not tracked")
    if _get_body(session, ctx.organization_id, req.to.anchor) is not None:
        raise LedgerError(409, "target anchor is already tracked")
    now = utcnow()
    try:
        project, _ = _resolve_project(session, ctx, req.document)
        body = TrackedBody(organization_id=ctx.organization_id, project_id=project.id,
                           cad_system=req.document.cad_system, document_id=req.document.document_id,
                           anchor=req.to.anchor, status="missing", created_at=now)  # live once CAD shows it
        _apply_facts(body, req.to, now)
        session.add(body)
        session.flush()
        for line in _lines_by_body(session, [source.id])[source.id]:  # type: ignore[index,list-item]
            session.add(FastenerLine(body_id=body.id, spec_key=line.spec_key, spec=line.spec, quantity=line.quantity,
                                     basis_holes=line.basis_holes, created_at=now, updated_at=now))
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise LedgerError(409, "target anchor is already tracked") from exc
    return body_out(session, body)


# --- commands ------------------------------------------------------------------------------------


class _LineEditor:
    """Edits one body's lines and records each change as an effect `{spec_key, spec, delta, basis_before}`."""

    def __init__(self, session: Session, body: TrackedBody, now: datetime):
        self.session, self.body, self.now = session, body, now
        self.lines = {line.spec_key: line for line in _lines_by_body(session, [body.id])[body.id]}  # type: ignore[index,list-item]
        self.effects: list[dict[str, Any]] = []

    def quantity(self, key: str) -> int:
        line = self.lines.get(key)
        return line.quantity if line else 0

    def basis(self, key: str) -> list[dict[str, Any]] | None:
        line = self.lines.get(key)
        return line.basis_holes if line else None

    def change(self, key: str, spec: dict[str, Any], quantity: int, basis: list[dict[str, Any]] | None,
               record: bool = True) -> None:
        line = self.lines.get(key)
        before_qty, before_basis = self.quantity(key), self.basis(key)
        if line is None and quantity <= 0:
            return
        if line is not None and quantity == before_qty and basis == before_basis:
            return
        if record:
            self.effects.append({"spec_key": key, "spec": spec, "delta": quantity - before_qty,
                                 "basis_before": before_basis})
        if quantity <= 0:
            assert line is not None
            self.session.delete(line)
            del self.lines[key]
            self.session.flush()  # so a re-insert of the same key later in this command cannot collide
            return
        if line is None:
            line = FastenerLine(body_id=self.body.id, spec_key=key, spec=spec, quantity=quantity, basis_holes=basis,
                                created_at=self.now, updated_at=self.now)
            self.lines[key] = line
        else:
            line.quantity, line.basis_holes, line.updated_at = quantity, basis, self.now
        self.session.add(line)

    def apply(self, intent: AddOp | SetOp | RemoveOp | ClearOp, holes: list[dict[str, Any]] | None) -> None:
        if isinstance(intent, AddOp):
            for item in intent.items:
                key = item.spec.key
                basis = self.basis(key) if key in self.lines else holes
                self.change(key, item.spec.model_dump(mode="json"), self.quantity(key) + (item.quantity or 0), basis)
        elif isinstance(intent, SetOp):
            for item in intent.items:
                self.change(item.spec.key, item.spec.model_dump(mode="json"), item.quantity or 0, holes)
        elif isinstance(intent, RemoveOp):
            for spec in intent.specs:
                self.change(spec.key, spec.model_dump(mode="json"), 0, None)
        else:
            for key, line in list(self.lines.items()):
                self.change(key, line.spec, 0, None)

    def reverse(self, effects: list[dict[str, Any]]) -> None:
        """Apply the inverse of recorded effects, newest first, clamping at 0 (0 deletes the line)."""
        for effect in reversed(effects):
            key = effect["spec_key"]
            quantity = max(0, self.quantity(key) - int(effect["delta"]))
            basis = effect["basis_before"] if effect["basis_before"] is not None else self.basis(key)
            self.change(key, effect["spec"], quantity, basis, record=False)


def apply_command(session: Session, ctx: Context, cmd: CommandIn) -> CommandResult:
    """Run one command idempotently, keyed by `cmd.capture_id`."""
    if not isinstance(cmd.intent, UndoOp):
        if cmd.body is None:
            raise LedgerError(422, f"body is required for {cmd.intent.op}")
        if not is_complete(cmd.intent):
            raise LedgerError(422, "every item needs a quantity (add needs at least 1)")
    capture_id = str(cmd.capture_id)
    # Each IntegrityError means a concurrent transaction committed a row we collided with (binding,
    # new body anchor, or this capture_id); Postgres waits for that commit, so a retry sees it. One
    # command can lose at most those three races in a row.
    attempts = 3
    for attempt in range(attempts):
        stored = session.get(Capture, capture_id)
        if stored is not None:
            return _replay(stored, ctx, cmd)
        try:
            result = _execute(session, ctx, cmd, capture_id)
            session.commit()
            return result
        except IntegrityError:
            session.rollback()
            if attempt == attempts - 1:
                raise
        except LedgerError:
            session.rollback()
            raise
    raise AssertionError("unreachable")


def _replay(stored: Capture, ctx: Context, cmd: CommandIn) -> CommandResult:
    same_caller = stored.organization_id == ctx.organization_id and stored.user_id == ctx.user_id
    same_intent = INTENT.dump_python(INTENT.validate_python(stored.intent), mode="json") == cmd.intent.model_dump(
        mode="json")
    same_anchor = stored.anchor == (cmd.body.anchor if cmd.body else None)
    if not (same_caller and same_intent and same_anchor):
        raise LedgerError(409, "capture_id was already used for a different command")
    return CommandResult.model_validate(stored.result)


def _execute(session: Session, ctx: Context, cmd: CommandIn, capture_id: str) -> CommandResult:
    now = utcnow()
    capture = Capture(id=capture_id, organization_id=ctx.organization_id, user_id=ctx.user_id,
                      anchor=cmd.body.anchor if cmd.body else None, text=cmd.text,
                      intent=cmd.intent.model_dump(mode="json"), created_at=now, status="noop")
    if isinstance(cmd.intent, UndoOp):
        # Undo never creates a project: an unknown document simply has nothing to undo.
        project = find_project(session, ctx.organization_id, cmd.document.cad_system, cmd.document.document_id)
        target = None
        if project is not None:
            capture.project_id = project.id
            target = session.exec(
                select(Capture)
                .where(Capture.organization_id == ctx.organization_id, Capture.project_id == project.id,
                       Capture.user_id == ctx.user_id, Capture.status == "applied")
                .order_by(col(Capture.created_at).desc())
                .limit(1)
                .with_for_update()
            ).first()
        if target is None:
            result = CommandResult(capture_id=capture_id, status="noop", summary="Nothing to undo", body=None,
                                   undone_capture_id=None)
        else:
            body = _reverse(session, target, now)
            capture.body_id, capture.status, capture.undone_capture_id = target.body_id, "undone", target.id
            result = CommandResult(capture_id=capture_id, status="undone", summary=_undo_summary(target),
                                   body=body_out(session, body) if body else None, undone_capture_id=target.id)
    else:
        assert cmd.body is not None
        project, _ = _resolve_project(session, ctx, cmd.document)
        capture.project_id = project.id
        body = _upsert_body(session, ctx, cmd.document, project, cmd.body, now)
        editor = _LineEditor(session, body, now)
        editor.apply(cmd.intent, [h.model_dump(mode="json") for h in cmd.holes] if cmd.holes is not None else None)
        session.flush()
        status = "applied" if editor.effects else "noop"
        summary = f"{_label(body)}: {describe(cmd.intent)}" + ("" if editor.effects else " (no change)")
        capture.body_id, capture.status, capture.effects = body.id, status, editor.effects
        result = CommandResult(capture_id=capture_id, status=status, summary=summary, body=body_out(session, body),
                               undone_capture_id=None)
    capture.result = result.model_dump(mode="json")
    session.add(capture)
    session.flush()
    return result


def _reverse(session: Session, target: Capture, now: datetime) -> TrackedBody | None:
    body = session.exec(select(TrackedBody).where(TrackedBody.id == target.body_id).with_for_update()).first()
    if body is not None:
        editor = _LineEditor(session, body, now)
        editor.reverse(target.effects)
        session.flush()
    target.status = "undone"
    session.add(target)
    return body


def _undo_summary(target: Capture) -> str:
    return f"Undid {target.result.get('summary', 'last change')}"


def undo_capture(session: Session, ctx: Context, capture_id: str) -> CommandResult:
    """Undo one specific capture of the caller's. Repeating it returns the same result and changes nothing."""
    target = session.exec(
        select(Capture)
        .where(Capture.id == capture_id, Capture.organization_id == ctx.organization_id,
               Capture.user_id == ctx.user_id)
        .with_for_update()
    ).first()
    if target is None:
        raise LedgerError(404, "capture not found")
    if target.intent.get("op") == "undo":
        raise LedgerError(409, "an undo cannot be undone")
    if target.status == "noop":
        return CommandResult(capture_id=target.id, status="noop", summary="Nothing to undo", body=None,
                             undone_capture_id=None)
    if target.status == "applied":
        _reverse(session, target, utcnow())
        session.commit()
    body = session.get(TrackedBody, target.body_id) if target.body_id is not None else None
    return CommandResult(capture_id=target.id, status="undone", summary=_undo_summary(target),
                         body=body_out(session, body) if body else None, undone_capture_id=target.id)


# --- reconcile and BOM ---------------------------------------------------------------------------


def reconcile(session: Session, ctx: Context, req: ReconcileIn) -> ReconcileOut:
    """Sync tracked bodies of one document with the bodies the CAD scan found (contracts.md §2)."""
    now = utcnow()
    present = {b.anchor: b for b in req.bodies}
    tracked = _document_bodies(session, ctx.organization_id, req.document.cad_system, req.document.document_id,
                               lock=True)
    marked_missing: list[str] = []
    revived: list[str] = []
    for body in tracked:
        if body.status == "retired":
            continue
        facts = present.get(body.anchor)
        if facts is not None:
            if body.status == "missing":
                body.status = "live"
                revived.append(body.anchor)
            _apply_facts(body, facts, now)
        elif req.complete and body.status == "live":
            body.status = "missing"
            body.updated_at = now
            marked_missing.append(body.anchor)
        else:
            continue
        session.add(body)
    session.commit()
    visible = [b for b in tracked if b.status != "retired"]
    return ReconcileOut(bodies=bodies_out(session, visible), marked_missing=marked_missing, revived=revived)


def bom(session: Session, ctx: Context, project_id: int) -> BomOut:
    project = session.get(LedgerProject, project_id)
    if project is None or project.organization_id != ctx.organization_id:
        raise LedgerError(404, "project not found")
    rows = session.exec(
        select(FastenerLine, TrackedBody)
        .join(TrackedBody, col(FastenerLine.body_id) == col(TrackedBody.id))
        .where(TrackedBody.organization_id == ctx.organization_id, TrackedBody.project_id == project.id,
               TrackedBody.status == "live")
        .order_by(FastenerLine.spec_key, TrackedBody.id)
    ).all()
    lines: dict[str, BomLine] = {}
    for line, body in rows:
        if line.spec_key not in lines:
            spec = FastenerSpec.model_validate(line.spec)
            lines[line.spec_key] = BomLine(spec_key=line.spec_key, label=spec.label, spec=spec, total=0, by_body=[])
        entry = lines[line.spec_key]
        subtotal = line.quantity * body.instance_count
        entry.by_body.append(BomBody(anchor=body.anchor, name=_label(body), quantity=line.quantity,
                                     instance_count=body.instance_count, subtotal=subtotal))
        entry.total += subtotal
    return BomOut(project=project_out(project), lines=list(lines.values()))
