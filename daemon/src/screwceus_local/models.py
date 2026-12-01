"""Wire models for the bridge (contract §1), the backend (§2) and the overlay API (§3).

Inbound models ignore unknown fields so either side can add fields without breaking the daemon.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter
from screwceus_fasteners import FastenerSpec, Fingerprint, HoleGroup, Intent

IntentAdapter: TypeAdapter = TypeAdapter(Intent)


class _In(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---- bridge (§1) ----


class DocumentInfo(_In):
    cad_system: str = "fusion"
    document_id: str | None = None
    name: str = ""
    timeline_at_end: bool = True


class BodyFacts(_In):
    token: str
    anchor: str | None = None
    name: str = ""
    component_name: str = ""
    component_id: str = ""
    instance_count: int = 1
    external: bool = False
    anchor_shared: bool = False  # selection only: another live body carries the same anchor
    fingerprint: Fingerprint

    @property
    def label(self) -> str:
        return self.component_name or self.name or "Body"

    def body_in(self) -> dict[str, Any]:
        return {
            "anchor": self.anchor,
            "name": self.name,
            "component_name": self.component_name,
            "instance_count": self.instance_count,
            "fingerprint": self.fingerprint.model_dump(mode="json"),
        }


class Selection(_In):
    document: DocumentInfo | None = None
    selected: list[BodyFacts] = []


class Scan(_In):
    document: DocumentInfo | None = None
    bodies: list[BodyFacts] = []
    complete: bool = False


# ---- backend (§2) ----


class ProjectOut(_In):
    id: int
    name: str


class LineOut(_In):
    spec_key: str
    spec: FastenerSpec
    label: str
    quantity: int
    basis_holes: list[HoleGroup] | None = None
    updated_at: str | None = None


class BodyOut(_In):
    anchor: str
    name: str = ""
    component_name: str = ""
    status: Literal["live", "missing", "retired"] = "live"
    instance_count: int = 1
    fingerprint: Fingerprint | None = None
    lines: list[LineOut] = []
    last_seen_at: str | None = None

    @property
    def label(self) -> str:
        return self.component_name or self.name or "Body"


class CommandResult(_In):
    capture_id: str
    status: Literal["applied", "undone", "noop"]
    summary: str = ""
    body: BodyOut | None = None
    undone_capture_id: str | None = None


# ---- overlay (§3) ----


class Service(BaseModel):
    backend: Literal["ok", "offline", "unauthenticated"] = "ok"
    fusion: Literal["ok", "unavailable", "busy"] = "ok"
    pending_writes: int = 0


class DriftFix(BaseModel):
    label: str
    intent: Intent


class LineView(BaseModel):
    spec_key: str
    label: str
    quantity: int
    instance_count: int
    total: int
    drift: str | None = None
    drift_fix: DriftFix | None = None


class SelectedBody(BaseModel):
    token: str
    anchor: str | None
    name: str
    component_name: str
    instance_count: int
    holes: list[HoleGroup]
    status: Literal["live", "missing", "retired", "untracked"]
    lines: list[LineView] = []


class SelectionView(BaseModel):
    kind: Literal["none", "body", "multiple", "external"] = "none"
    body: SelectedBody | None = None


class IssueAction(BaseModel):
    action: Literal["relink", "copy", "fresh", "retire", "dismiss"]
    label: str
    token: str | None = None


class Issue(BaseModel):
    id: str
    kind: Literal["missing", "duplicate", "similar"]
    message: str
    anchor: str | None = None
    actions: list[IssueAction] = []


class BomTotal(BaseModel):
    spec_key: str
    label: str
    total: int


class OverlayContext(BaseModel):
    service: Service = Service()
    document: DocumentInfo | None = None
    project: ProjectOut | None = None
    selection: SelectionView = SelectionView()
    issues: list[Issue] = []
    bom: list[BomTotal] = []


class PreviewWarning(BaseModel):
    code: str
    message: str


class Suggestion(BaseModel):
    label: str
    intent: Intent
    summary: str


class Preview(BaseModel):
    ok: bool
    source: Literal["grammar", "claude"] | None = None
    intent: Intent | None = None
    summary: str | None = None
    warnings: list[PreviewWarning] = []
    suggestion: Suggestion | None = None
    error: str | None = None
    can_ask_claude: bool = False


class ActionResult(BaseModel):
    ok: bool
    message: str
    pending: bool = False
    context: OverlayContext
