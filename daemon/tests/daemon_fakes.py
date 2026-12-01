"""In-memory fakes for the Fusion bridge and the Screwceus API, following contract §1 and §2 shapes."""

from __future__ import annotations

import uuid

from screwceus_fasteners import FastenerSpec, Fingerprint, HoleGroup
from screwceus_local.backend import BackendError, BackendOffline, BackendUnauthenticated
from screwceus_local.bridge import BridgeError, FusionUnavailable
from screwceus_local.models import (
    BodyFacts,
    BodyOut,
    CommandResult,
    DocumentInfo,
    LineOut,
    ProjectOut,
    Scan,
    Selection,
)

DOC_ID = "urn:adsk.wipprod:dm.lineage:abc"


def fingerprint(holes=((3.4, 4),), volume=3500.0, faces=18) -> Fingerprint:
    return Fingerprint(
        bbox_mm=(5.0, 20.0, 40.0), volume_mm3=volume, area_mm2=2200.0, face_count=faces,
        holes=tuple(HoleGroup(diameter_mm=d, count=c) for d, c in holes),
    )


def facts(token: str, anchor: str | None = None, name: str = "Body1", component: str = "Bracket",
          fp: Fingerprint | None = None, external: bool = False, instances: int = 1) -> BodyFacts:
    return BodyFacts(token=token, anchor=anchor, name=name, component_name=component, component_id=f"c-{component}",
                     instance_count=instances, external=external, fingerprint=fp or fingerprint())


def line(spec_key: str, quantity: int, basis=((3.4, 4),)) -> LineOut:
    spec = FastenerSpec.from_key(spec_key)
    basis_holes = None if basis is None else [HoleGroup(diameter_mm=d, count=c) for d, c in basis]
    return LineOut(spec_key=spec_key, spec=spec, label=spec.label, quantity=quantity, basis_holes=basis_holes)


def tracked(anchor: str, lines=(), status="live", name="Body1", component="Bracket", fp=None) -> BodyOut:
    return BodyOut(anchor=anchor, name=name, component_name=component, status=status,
                   fingerprint=fp or fingerprint(), lines=list(lines))


class FakeBridge:
    def __init__(self, bodies: list[BodyFacts] | None = None, saved: bool = True) -> None:
        self.document = DocumentInfo(document_id=DOC_ID if saved else None, name="Drone Frame v14")
        self.bodies = {b.token: b for b in bodies or []}
        self.selected: list[str] = []
        self.error: FusionUnavailable | None = None
        self.complete = True
        self.calls: list[str] = []

    async def selection(self) -> Selection:
        self.calls.append("selection")
        if self.error:
            raise self.error
        owners: dict[str, int] = {}
        for body in self.bodies.values():
            if body.anchor:
                owners[body.anchor] = owners.get(body.anchor, 0) + 1
        selected = [self.bodies[t] for t in self.selected]
        return Selection(document=self.document, selected=[  # like the add-in: flag shared anchors
            b.model_copy(update={"anchor_shared": bool(b.anchor) and owners[b.anchor] > 1}) for b in selected
        ])

    async def scan(self) -> Scan:
        self.calls.append("scan")
        if self.error:
            raise self.error
        return Scan(document=self.document, bodies=list(self.bodies.values()), complete=self.complete)

    async def tag(self, token: str, anchor: str) -> BodyFacts:
        self.calls.append(f"tag:{token}:{anchor}")
        if token not in self.bodies:
            raise BridgeError(404, "not_found")
        if self.bodies[token].external:
            raise BridgeError(409, "external")
        for key, body in self.bodies.items():
            if body.anchor == anchor:
                self.bodies[key] = body.model_copy(update={"anchor": None})
        self.bodies[token] = self.bodies[token].model_copy(update={"anchor": anchor})
        return self.bodies[token]

    async def aclose(self) -> None:
        pass


class FakeBackend:
    def __init__(self, bodies: list[BodyOut] | None = None) -> None:
        self.project = ProjectOut(id=1, name="Drone Frame v14")
        self.bodies = {b.anchor: b for b in bodies or []}
        self.offline = False
        self.unauthenticated = False
        self.reject: BackendError | None = None
        self.commands: list[dict] = []
        self.results: dict[str, CommandResult] = {}
        self.reconciles: list[dict] = []
        self.copies: list[dict] = []
        self.retired: list[str] = []
        self.bom_lines: list[dict] = [{"spec_key": "screw:M3:L12:-", "label": "M3×12 screw", "total": 8,
                                       "spec": {}, "by_body": []}]

    def _check(self) -> None:
        if self.offline:
            raise BackendOffline("connection refused")
        if self.unauthenticated:
            raise BackendUnauthenticated("token rejected")

    async def resolve_document(self, document: dict) -> ProjectOut:
        self._check()
        return self.project

    async def document_bodies(self, cad_system: str, document_id: str):
        self._check()
        return self.project, [b for b in self.bodies.values() if b.status != "retired"]

    async def reconcile(self, payload: dict) -> dict:
        self._check()
        self.reconciles.append(payload)
        present = {b["anchor"] for b in payload["bodies"]}
        for anchor, body in list(self.bodies.items()):
            if anchor in present and body.status == "missing":
                self.bodies[anchor] = body.model_copy(update={"status": "live"})
            elif payload["complete"] and anchor not in present and body.status == "live":
                self.bodies[anchor] = body.model_copy(update={"status": "missing"})
        return {"bodies": list(self.bodies.values()), "marked_missing": [], "revived": []}

    async def command(self, payload: dict) -> CommandResult:
        self._check()
        if self.reject:
            raise self.reject
        self.commands.append(payload)
        if payload["capture_id"] in self.results:
            return self.results[payload["capture_id"]]
        result = CommandResult(capture_id=payload["capture_id"], status="applied", summary="Bracket: applied")
        self.results[payload["capture_id"]] = result
        return result

    async def copy_body(self, document: dict, from_anchor: str, to: dict) -> BodyOut:
        self._check()
        self.copies.append({"from_anchor": from_anchor, "to": to})
        source = self.bodies[from_anchor]
        row = BodyOut(anchor=to["anchor"], name=to["name"], component_name=to["component_name"],
                      fingerprint=to["fingerprint"], lines=source.lines, status="missing")  # like the API
        self.bodies[row.anchor] = row
        return row

    async def retire(self, anchor: str) -> BodyOut:
        self._check()
        self.retired.append(anchor)
        self.bodies[anchor] = self.bodies[anchor].model_copy(update={"status": "retired"})
        return self.bodies[anchor]

    async def bom(self, project_id: int) -> dict:
        self._check()
        return {"project": self.project.model_dump(), "lines": self.bom_lines}

    async def device_code(self, client_name: str) -> dict:
        return {"device_code": "dev", "user_code": "ABCD-EFGH", "verification_uri": "http://x/connect",
                "verification_uri_complete": "http://x/connect?code=ABCD-EFGH", "expires_in": 600, "interval": 2}

    async def aclose(self) -> None:
        pass


class FakeTokens:
    def __init__(self, token: str | None = "scw_pat_test") -> None:
        self.token = token

    def get(self) -> str | None:
        return self.token

    def set(self, token: str) -> None:
        self.token = token


def new_anchor() -> str:
    return str(uuid.uuid4())
