"""The daemon's one deep module. HTTP routes and MCP tools are thin adapters over `Core`.

Latency budget: `preview` touches no network (grammar + cached holes); `context(cached=True)` is a
dict lookup; a full context is two bridge reads (scan throttled to once per 3 s) plus backend reads.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import math
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import ValidationError
from screwceus_fasteners import (
    AddOp,
    ItemQty,
    UndoOp,
    describe,
    fitting_hole_count,
    is_complete,
    is_match,
    parse,
    resolve_quantities,
)

from . import claude as claude_mod
from .backend import BackendClient, BackendError, BackendOffline, BackendUnauthenticated
from .bridge import BridgeClient, BridgeError, FusionUnavailable
from .logic import derive_issues, grammar_preview, reconcile_bodies, selection_view
from .models import (
    ActionResult,
    BodyOut,
    BomTotal,
    DocumentInfo,
    IntentAdapter,
    OverlayContext,
    Preview,
    ProjectOut,
    Scan,
    Service,
)
from .outbox import Outbox

log = logging.getLogger(__name__)

RECONCILE_INTERVAL_S = 3.0
RETRY_INTERVAL_S = 10.0
CLIENT_NAME = "screwceus-local"
NOT_SIGNED_IN = "Sign in first: run `screwceus-local login`"


ACCOUNT_KEY = "_account"  # outbox-only field: which sign-in queued the command; never sent


def rebind_implicit_quantities(text: str, intent, holes: list) -> Any:
    """Recount quantities the user didn't say ("add m3x12") against the body selected at commit.

    The preview filled them from whatever body was selected while typing; the selection may have changed.
    """
    spoken = parse(text).intent
    if not (isinstance(intent, AddOp) and isinstance(spoken, AddOp) and len(spoken.items) == len(intent.items)):
        return intent
    items = [
        ItemQty(spec=item.spec, quantity=fitting_hole_count(item.spec, holes) or 1)
        if said.quantity is None else item
        for item, said in zip(intent.items, spoken.items, strict=True)
    ]
    return AddOp(items=items)


class CoreError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class Tokens(Protocol):
    def get(self) -> str | None: ...
    def set(self, token: str) -> None: ...


@dataclass
class DocState:
    scan: Scan | None = None
    reconciled_at: float = -math.inf
    project: ProjectOut | None = None
    bodies: list[BodyOut] = field(default_factory=list)
    bom: list[BomTotal] = field(default_factory=list)
    context: OverlayContext | None = None


def doc_key(doc: DocumentInfo) -> str:
    return doc.document_id or f"unsaved:{doc.name}"


def doc_ref(doc: DocumentInfo) -> dict[str, Any]:
    return {"cad_system": doc.cad_system, "document_id": doc.document_id, "name": doc.name}


async def poll_device_token(
    backend: BackendClient, device_code: str, interval: float, expires_in: float,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> str | None:
    """Poll /v1/device/token until approved (returns the PAT) or expired/denied (returns None)."""
    waited = 0.0
    interval = max(1.0, float(interval))
    while waited < expires_in:
        await sleep(interval)
        waited += interval
        try:
            data = await backend.device_token(device_code)
        except BackendOffline:
            continue
        except BackendError as exc:
            if exc.detail == "authorization_pending":
                continue
            if exc.detail == "slow_down":
                interval += 1
                continue
            log.warning("device login stopped: %s", exc.detail)
            return None
        return data.get("access_token")
    return None


class Core:
    def __init__(
        self,
        bridge: BridgeClient,
        backend: BackendClient,
        outbox: Outbox,
        tokens: Tokens,
        claude_runner: claude_mod.Runner = claude_mod.subprocess_runner,
        claude_available: bool | None = None,
        clock: Callable[[], float] = time.monotonic,
        reconcile_interval: float = RECONCILE_INTERVAL_S,
        retry_interval: float = RETRY_INTERVAL_S,
    ) -> None:
        self.bridge = bridge
        self.backend = backend
        self.outbox = outbox
        self.tokens = tokens
        self.claude_runner = claude_runner
        self.claude_available = claude_mod.claude_installed() if claude_available is None else claude_available
        self.clock = clock
        self.reconcile_interval = reconcile_interval
        self.retry_interval = retry_interval
        self.dismissed: set[str] = set()
        self._docs: dict[str, DocState] = {}
        self._active_key: str | None = None
        self._backend_status = "ok"
        self._hint = False
        self._seen_account: str | None = None
        self._context_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._flush_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._retry_task: asyncio.Task | None = None
        self._refresh_task: asyncio.Task | None = None

    # ---- lifecycle ----

    async def start(self) -> None:
        self._retry_task = asyncio.create_task(self._retry_loop())

    async def stop(self) -> None:
        tasks = [t for t in (self._retry_task, self._refresh_task, *self._tasks) if t]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self.bridge.aclose()
        await self.backend.aclose()

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # ---- context ----

    async def context(self, cached: bool = False, reconcile: bool = True) -> OverlayContext:
        self._check_account()
        if cached:
            state = self._docs.get(self._active_key) if self._active_key else None
            if state and state.context:
                service = state.context.service.model_copy(update={"pending_writes": self.outbox.pending_count()})
                return state.context.model_copy(update={"service": service})
        async with self._context_lock:
            return await self._build_context(reconcile)

    def _status_now(self) -> str:
        return "unauthenticated" if not self.tokens.get() else self._backend_status

    async def _build_context(self, reconcile: bool = True) -> OverlayContext:
        service = Service(pending_writes=self.outbox.pending_count(), backend=self._status_now())
        try:
            selection = await self.bridge.selection()
        except FusionUnavailable as exc:
            service.fusion = exc.status
            last = self._docs[self._active_key].context if self._active_key in self._docs else None
            if exc.status == "busy" and last is not None:
                return last.model_copy(update={"service": service})
            return OverlayContext(service=service)

        doc = selection.document
        if doc is None:
            self._active_key = None
            return OverlayContext(service=service)

        key = doc_key(doc)
        self._active_key = key
        state = self._docs.setdefault(key, DocState())
        if reconcile:
            await self._maybe_reconcile(doc, state)
        if doc.document_id:
            await self._refresh_backend(doc, state)
        service.backend = self._status_now()

        tracked = {b.anchor: b for b in state.bodies} if doc.document_id else {}
        scan_bodies = state.scan.bodies if state.scan else []
        ctx = OverlayContext(
            service=service,
            document=doc,
            project=state.project if doc.document_id else None,
            selection=selection_view(selection.selected, tracked),
            issues=derive_issues(scan_bodies, state.bodies, self.dismissed) if doc.document_id else [],
            bom=state.bom if doc.document_id else [],
        )
        state.context = ctx
        return ctx

    async def _maybe_reconcile(self, doc: DocumentInfo, state: DocState, force: bool = False) -> None:
        now = self.clock()
        if not (force or self._hint or now - state.reconciled_at >= self.reconcile_interval):
            return
        try:
            scan = await self.bridge.scan()
        except FusionUnavailable:
            return
        self._hint = False
        state.reconciled_at = now
        if scan.document is not None and doc_key(scan.document) != doc_key(doc):
            return  # the active document changed between the two bridge reads
        state.scan = scan
        if not doc.document_id or not self.tokens.get():
            return
        payload = {"document": doc_ref(doc), "complete": scan.complete, "bodies": reconcile_bodies(scan.bodies)}
        try:
            await self.backend.reconcile(payload)
        except BackendOffline:
            self._backend_status = "offline"
        except BackendUnauthenticated:
            self._backend_status = "unauthenticated"
        except BackendError as exc:
            log.warning("reconcile rejected: %s", exc)

    async def _refresh_backend(self, doc: DocumentInfo, state: DocState) -> None:
        try:
            if state.project is not None:
                (project, bodies), bom = await asyncio.gather(
                    self.backend.document_bodies(doc.cad_system, doc.document_id),
                    self.backend.bom(state.project.id),
                )
                if project is None or project.id != state.project.id:
                    bom = await self.backend.bom(project.id) if project else {"lines": []}
            else:
                project, bodies = await self.backend.document_bodies(doc.cad_system, doc.document_id)
                bom = await self.backend.bom(project.id) if project else {"lines": []}
        except BackendOffline:
            self._backend_status = "offline"
            return
        except BackendUnauthenticated:
            self._backend_status = "unauthenticated"
            return
        except BackendError as exc:
            log.warning("backend read failed: %s", exc)
            return
        self._backend_status = "ok"
        state.project, state.bodies = project, bodies
        state.bom = [BomTotal(spec_key=b["spec_key"], label=b["label"], total=b["total"]) for b in bom.get("lines", [])]

    def _check_account(self) -> None:
        """Cached bodies, issues and totals belong to one sign-in; drop them when it changes."""
        account = self._account()
        if self._seen_account is not None and account != self._seen_account:
            self._docs.clear()
            self._active_key = None
            self.dismissed.clear()
        self._seen_account = account

    def _kick_refresh(self) -> None:
        """Reconcile and refresh in the background; the caller doesn't wait for a full scan."""
        self._hint = True
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = asyncio.ensure_future(self._background_refresh())

    async def _result_context(self) -> OverlayContext:
        """Context for an action result: the cached one, never waiting on a scan or the context lock.

        The action already applied; a slow response here would make the overlay time out and invite a
        retry that applies it twice. The overlay polls, so the background refresh shows up within ~2 s.
        """
        self._kick_refresh()
        self._check_account()
        state = self._docs.get(self._active_key) if self._active_key else None
        if state and state.context:
            return await self.context(cached=True)
        return OverlayContext(service=Service(pending_writes=self.outbox.pending_count(), backend=self._status_now()))

    def _account(self) -> str:
        token = self.tokens.get() or ""
        return hashlib.sha256(token.encode()).hexdigest()[:16]

    def _patch_scan(self, doc: DocumentInfo, tagged) -> None:
        """Apply a tag we just wrote to the cached scan, so issues don't treat the body as untagged."""
        state = self._docs.get(doc_key(doc))
        if not state or not state.scan:
            return
        bodies = [
            tagged if b.token == tagged.token
            else b.model_copy(update={"anchor": None}) if b.anchor == tagged.anchor
            else b
            for b in state.scan.bodies
        ]
        state.scan = state.scan.model_copy(update={"bodies": bodies})

    def _cached_holes(self) -> list:
        state = self._docs.get(self._active_key) if self._active_key else None
        body = state.context.selection.body if state and state.context else None
        return list(body.holes) if body else []

    # ---- preview ----

    def preview(self, text: str) -> Preview:
        """Grammar only, against the holes of the last context's selected body. No I/O."""
        return grammar_preview(text, self._cached_holes(), self.claude_available)

    async def ask_claude(self, text: str) -> Preview:
        if not self.claude_available and not claude_mod.claude_installed():
            return Preview(ok=False, source="claude", error="Claude Code isn't installed (no `claude` on PATH)")
        return await claude_mod.ask_claude(text, self._cached_holes(), runner=self.claude_runner)

    # ---- writes ----

    async def _fail(self, message: str) -> ActionResult:
        return ActionResult(ok=False, message=message, context=await self.context(cached=True))

    async def commit(self, text: str, intent: dict | None = None, expected_anchor: str | None = None) -> ActionResult:
        if intent is not None:
            try:
                parsed = IntentAdapter.validate_python(intent)
            except ValidationError as exc:
                return await self._fail(f"That command isn't valid: {exc.errors()[0]['msg']}")
        else:
            result = parse(text)
            if result.intent is None:
                return await self._fail(result.error or "didn't understand that")
            parsed = result.intent
        if isinstance(parsed, UndoOp):
            return await self.undo()

        self._check_account()
        async with self._write_lock:
            try:
                selection = await self.bridge.selection()
            except FusionUnavailable as exc:
                return await self._fail(str(exc))
            doc = selection.document
            if doc is None:
                return await self._fail("Open a design in Fusion")
            if len(selection.selected) != 1:
                return await self._fail("Select one body")
            if not doc.document_id:
                return await self._fail("Save the design first")
            body = selection.selected[0]
            if body.external:
                return await self._fail("That body is in a referenced design")

            if expected_anchor is not None and body.anchor != expected_anchor:
                return await self._fail("The selection changed; select that body again")
            if body.anchor_shared:
                return await self._fail(
                    "Another body shares this fastener list. Choose Copy or Start empty under Issues first"
                )

            holes = list(body.fingerprint.holes)
            parsed = rebind_implicit_quantities(text, parsed, holes)
            parsed, _ = resolve_quantities(parsed, holes)
            if not is_complete(parsed):
                return await self._fail("Say how many, e.g. 'add 3 m3x12 screws'")

            if body.anchor is None:
                try:
                    body = await self.bridge.tag(body.token, str(uuid.uuid4()))
                except (FusionUnavailable, BridgeError) as exc:
                    return await self._fail(f"Couldn't tag the body: {exc}")
                self._patch_scan(doc, body)

            payload = {
                "capture_id": str(uuid.uuid4()),
                "document": doc_ref(doc),
                "body": body.body_in(),
                "text": text,
                "intent": IntentAdapter.dump_python(parsed, mode="json"),
                "holes": [h.model_dump(mode="json") for h in holes],
            }
            return await self._send(doc, payload, f"{body.label}: {describe(parsed)}")

    async def undo(self) -> ActionResult:
        async with self._write_lock:
            try:
                doc = (await self.bridge.selection()).document
            except FusionUnavailable:
                state = self._docs.get(self._active_key) if self._active_key else None
                doc = state.context.document if state and state.context else None
            if doc is None:
                return await self._fail("Open a design in Fusion")
            if not doc.document_id:
                return await self._fail("Save the design first")
            payload = {
                "capture_id": str(uuid.uuid4()),
                "document": doc_ref(doc),
                "body": None,
                "text": "undo",
                "intent": {"op": "undo"},
                "holes": [],
            }
            return await self._send(doc, payload, "undo last change")

    async def _send(self, doc: DocumentInfo, payload: dict, summary: str) -> ActionResult:
        """POST the command, or queue it when the API is unreachable. Queued commands keep their order."""
        account = self._account()  # the sign-in this command was made under, even if it changes mid-request
        if self.outbox.pending_count():
            await self.flush_outbox()
        queue = self.outbox.pending_count() > 0
        result = None
        if not queue:
            try:
                state = self._docs.setdefault(doc_key(doc), DocState())
                if state.project is None and payload["intent"]["op"] != "undo":
                    state.project = await self.backend.resolve_document(doc_ref(doc))
                result = await self.backend.command(payload)
                self._backend_status = "ok"
            except BackendOffline:
                self._backend_status = "offline"
                queue = True
            except BackendUnauthenticated:
                self._backend_status = "unauthenticated"
                return await self._fail(NOT_SIGNED_IN)
            except BackendError as exc:
                return await self._fail(f"Screwceus rejected that: {exc.detail}")
        if queue:
            self.outbox.add({**payload, ACCOUNT_KEY: account})
            message = f"{summary} (offline, will sync)"
            return ActionResult(ok=True, message=message, pending=True, context=await self._result_context())
        if result.status == "noop":
            message = "Nothing to undo"
        else:
            message = result.summary or summary
        return ActionResult(ok=True, message=message, context=await self._result_context())

    async def flush_outbox(self) -> int:
        """Retry queued commands in order with their original capture_id. Returns how many were sent."""
        sent = 0
        async with self._flush_lock:
            for payload in self.outbox.pending():
                capture_id = payload["capture_id"]
                account = payload.pop(ACCOUNT_KEY, None)
                if account is not None and account != self._account():
                    self.outbox.rejected(capture_id, "queued under a different sign-in")
                    continue
                try:
                    await self.backend.command(payload)
                except BackendOffline as exc:
                    self.outbox.attempt_failed(capture_id, str(exc))
                    self._backend_status = "offline"
                    break
                except BackendUnauthenticated:
                    self._backend_status = "unauthenticated"
                    break
                except BackendError as exc:
                    log.warning("queued command %s rejected: %s", capture_id, exc)
                    self.outbox.rejected(capture_id, f"{exc.status_code} {exc.detail}")
                    continue
                self.outbox.sent(capture_id)
                self._backend_status = "ok"
                sent += 1
        if sent:
            self._hint = True
        return sent

    async def _retry_loop(self) -> None:
        while True:
            await asyncio.sleep(self.retry_interval)
            try:
                if self.outbox.pending_count() and await self.flush_outbox():
                    await self._background_refresh()  # replayed writes can revive bodies; reconcile now
            except Exception:
                log.exception("outbox retry failed")

    # ---- issues ----

    async def issue(self, issue_id: str, action: str, token: str | None = None) -> ActionResult:
        async with self._write_lock:
            ctx = await self.context(cached=True)
            issue = next((i for i in ctx.issues if i.id == issue_id), None)
            if issue is None or ctx.document is None:
                return await self._fail("That issue is no longer there")
            choice = next(
                (a for a in issue.actions if a.action == action and (a.token is None or a.token == token)), None
            )
            if choice is None:
                return await self._fail(f"'{action}' isn't available for that issue")
            doc = ctx.document
            facts = None
            if choice.token:
                state = self._docs.get(doc_key(doc))
                bodies = state.scan.bodies if state and state.scan else []
                facts = next((b for b in bodies if b.token == choice.token), None)
                if facts is None:
                    return await self._fail("That body is gone; refresh and try again")
                expected = None if issue.kind == "similar" else issue.anchor
                if choice.action in ("copy", "fresh") and facts.anchor != expected:
                    return await self._fail("That body's fastener list changed; refresh and try again")
            try:
                message = await self._run_action(doc, issue.anchor, choice.action, facts)
            except FusionUnavailable as exc:
                return await self._fail(str(exc))
            except BridgeError as exc:
                return await self._fail(f"Fusion couldn't do that: {exc.error}")
            except BackendOffline:
                self._backend_status = "offline"
                return await self._fail("Screwceus is offline; try again when it's back")
            except BackendUnauthenticated:
                self._backend_status = "unauthenticated"
                return await self._fail(NOT_SIGNED_IN)
            except BackendError as exc:
                return await self._fail(f"Screwceus rejected that: {exc.detail}")
            except CoreError as exc:
                return await self._fail(exc.message)
            if choice.action == "dismiss":
                self.dismissed.add(issue_id)
            return ActionResult(ok=True, message=message, context=await self._result_context())

    async def _run_action(self, doc: DocumentInfo, anchor: str | None, action: str, facts) -> str:
        if action == "dismiss":
            return "Dismissed"
        if action == "retire":
            row = await self.backend.retire(anchor)
            return f"Retired {row.label}"
        if action == "relink":
            scan = await self.bridge.scan()
            if not scan.complete or scan.document is None or doc_key(scan.document) != doc_key(doc):
                raise CoreError("Fusion is mid-edit or on another design; try again", 409)
            if any(b.anchor == anchor for b in scan.bodies):
                raise CoreError("The original body is back; nothing to relink", 409)
            candidate = next((b for b in scan.bodies if b.token == facts.token), None)
            state = self._docs.get(doc_key(doc))
            row = next((b for b in (state.bodies if state else []) if b.anchor == anchor), None)
            if (candidate is None or candidate.anchor is not None or row is None or row.fingerprint is None
                    or not is_match(candidate.fingerprint, row.fingerprint)):
                raise CoreError("That body changed; refresh and try again", 409)
            tagged = await self.bridge.tag(facts.token, anchor)
            return f"Relinked to {tagged.label}"
        new_anchor = str(uuid.uuid4())
        if action == "fresh":
            tagged = await self.bridge.tag(facts.token, new_anchor)
            return f"{tagged.label} now has its own empty fastener list"
        # copy: create the tracked row first; it starts `missing` and turns live once a reconcile sees its
        # anchor in CAD. If tagging fails, the row stays missing and never counts toward totals.
        to = {**facts.body_in(), "anchor": new_anchor}
        await self.backend.copy_body(doc_ref(doc), anchor, to)
        tagged = await self.bridge.tag(facts.token, new_anchor)
        return f"Copied fasteners to {tagged.label}"

    # ---- reads, login, hints ----

    async def bom(self) -> dict:
        ctx = await self.context()  # reconcile first so deleted bodies don't count (throttled; never raises)
        doc = ctx.document  # the document just reconciled, not a second selection read
        if doc is None or not doc.document_id:
            raise CoreError("Open a saved design in Fusion", 409)
        state = self._docs.setdefault(doc_key(doc), DocState())
        try:
            if state.project is None:
                state.project = await self.backend.resolve_document(doc_ref(doc))
            return await self.backend.bom(state.project.id)
        except BackendOffline as exc:
            self._backend_status = "offline"
            raise CoreError("Screwceus is offline", 503) from exc
        except BackendUnauthenticated as exc:
            self._backend_status = "unauthenticated"
            raise CoreError(NOT_SIGNED_IN, 403) from exc
        except BackendError as exc:
            raise CoreError(exc.detail, 502) from exc

    async def login(self) -> dict:
        try:
            data = await self.backend.device_code(CLIENT_NAME)
        except BackendOffline as exc:
            raise CoreError("Screwceus is offline", 503) from exc
        except BackendError as exc:
            raise CoreError(exc.detail, 502) from exc
        self._spawn(self._finish_login(data))
        return {"verification_uri_complete": data["verification_uri_complete"], "user_code": data["user_code"]}

    async def _finish_login(self, data: dict) -> None:
        token = await poll_device_token(
            self.backend, data["device_code"], data.get("interval", 2), data.get("expires_in", 600)
        )
        if token:
            self.tokens.set(token)
            self._check_account()
            self._backend_status = "ok"
            self._hint = True
            await self.flush_outbox()

    def hint(self, event: str) -> None:
        """From the add-in on save/activate: reconcile on the next context, and start one now."""
        if event == "activated":
            self._active_key = None  # the cached context may belong to another document
        self._kick_refresh()

    async def _background_refresh(self) -> None:
        try:
            await self.context()
        except Exception:
            log.exception("hinted refresh failed")
