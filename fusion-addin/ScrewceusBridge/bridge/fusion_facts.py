"""Fusion-side operations: selection, scan and tag. MAIN THREAD ONLY.

Everything here talks to the ``adsk`` API, so it only runs inside Fusion, from the custom
event handler (see ``dispatcher``). It extracts raw numbers and hands them to the pure modules
(``facts``, ``holes``) for the decisions and JSON shapes.

Bodies are always reported as their *native* body (the component definition's body, not an
assembly-context proxy), so the anchor attribute is shared by every instance of a component.
"""

from __future__ import annotations

import contextlib
import logging
import math
from collections.abc import Iterator

import adsk.core
import adsk.fusion

from .config import ATTRIBUTE_GROUP, ATTRIBUTE_NAME, MAX_SELECTED_BODIES
from .errors import external, no_design, not_found
from .facts import RawCylinder, body_facts, build_fingerprint, document_info, scan_complete, timeline_at_end
from .holes import holes_from_faces

log = logging.getLogger("screwceus.bridge")

_TWO_PI = 2.0 * math.pi
_RADIUS_MATCH_CM = 1e-4
_MAX_OCCURRENCE_BODIES = 256  # bodies walked under one selected occurrence before giving up
_HOLE_CACHE_LIMIT = 5000

# Shape key -> hole list. Hole extraction walks every face, so repeat scans reuse it when a
# body's cheap facts are unchanged. A first scan that overruns the 2 s HTTP wait still fills
# the cache, so the next scan answers in time.
_hole_cache: dict[tuple, list[dict]] = {}


# --------------------------------------------------------------------------------------------
# Design / document


def active_design() -> adsk.fusion.Design | None:
    app = adsk.core.Application.get()
    design = adsk.fusion.Design.cast(app.activeProduct)
    if design is not None:
        return design
    doc = app.activeDocument
    if doc is None:
        return None
    try:  # e.g. the Manufacture workspace is active: the design is still in the document
        return adsk.fusion.Design.cast(doc.products.itemByProductType("DesignProductType"))
    except Exception:  # noqa: BLE001
        return None


def _document(design: adsk.fusion.Design) -> dict:
    doc = None
    with contextlib.suppress(Exception):
        doc = design.parentDocument
    if doc is None:
        doc = adsk.core.Application.get().activeDocument
    document_id = None
    try:
        data_file = doc.dataFile
        if data_file is not None:
            document_id = data_file.id or None
    except Exception:  # noqa: BLE001 - unsaved documents have no data file
        document_id = None
    is_direct = False
    marker = count = None
    try:
        is_direct = design.designType == adsk.fusion.DesignTypes.DirectDesignType
        if not is_direct:
            timeline = design.timeline
            marker, count = timeline.markerPosition, timeline.count
    except Exception:
        log.exception("could not read timeline")
    return document_info(
        document_id=document_id,
        name=doc.name if doc is not None else "",
        timeline_at_end=timeline_at_end(is_direct=is_direct, marker_position=marker, count=count),
    )


def _all_components(design: adsk.fusion.Design) -> Iterator[adsk.fusion.Component]:
    root = design.rootComponent
    seen = {root.id}
    yield root
    components = design.allComponents
    for i in range(components.count):
        comp = components.item(i)
        if comp.id in seen:
            continue
        seen.add(comp.id)
        yield comp


def _occurrence_is_external(occ: adsk.fusion.Occurrence) -> bool:
    """True if the occurrence, or any occurrence above it, references an external design."""
    current = occ
    depth = 0
    while current is not None and depth < 64:
        if current.isReferencedComponent:
            return True
        current = current.assemblyContext
        depth += 1
    return False


class DesignIndex:
    """Per-request cache of instance counts and external (xref) flags, keyed by Component.id."""

    def __init__(self, design: adsk.fusion.Design) -> None:
        self.design = design
        self.root = design.rootComponent
        self.root_id = self.root.id
        self._info: dict[str, tuple[int, bool]] = {}

    def prime(self) -> None:
        """Fill the cache for every component with one pass over all occurrences (for scans)."""
        counts: dict[str, int] = {}
        externals: set[str] = set()
        occurrences = self.root.allOccurrences
        for i in range(occurrences.count):
            occ = occurrences.item(i)
            cid = occ.component.id
            counts[cid] = counts.get(cid, 0) + 1
            if cid not in externals and _occurrence_is_external(occ):
                externals.add(cid)
        for cid, n in counts.items():
            self._info[cid] = (n, cid in externals)

    def component_info(self, comp: adsk.fusion.Component) -> tuple[int, bool]:
        """(instance_count, external) for a component definition."""
        cid = comp.id
        if cid == self.root_id:
            return 1, False
        cached = self._info.get(cid)
        if cached is not None:
            return cached
        occurrences = self.root.allOccurrencesByComponent(comp)
        n = occurrences.count
        ext = any(_occurrence_is_external(occurrences.item(i)) for i in range(n))
        self._info[cid] = (max(1, n), ext)
        return self._info[cid]


# --------------------------------------------------------------------------------------------
# Bodies


def _native(body: adsk.fusion.BRepBody) -> adsk.fusion.BRepBody:
    native = body.nativeObject  # None when the body is already native
    return native if native is not None else body


def _xyz(p) -> tuple[float, float, float]:
    return (p.x, p.y, p.z)


def _face_span(face: adsk.fusion.BRepFace, radius_cm: float) -> float | None:
    """How far the face wraps around its axis, from its circular edges; None if unknown."""
    best: float | None = None
    circle_type = adsk.core.Circle3D.classType()
    arc_type = adsk.core.Arc3D.classType()
    edges = face.edges
    for i in range(edges.count):
        geom = edges.item(i).geometry
        kind = geom.objectType
        if kind == circle_type:
            if abs(adsk.core.Circle3D.cast(geom).radius - radius_cm) <= _RADIUS_MATCH_CM:
                return _TWO_PI
        elif kind == arc_type:
            arc = adsk.core.Arc3D.cast(geom)
            if abs(arc.radius - radius_cm) <= _RADIUS_MATCH_CM:
                sweep = (arc.endAngle - arc.startAngle) % _TWO_PI
                if sweep <= 1e-9:
                    sweep = _TWO_PI
                best = sweep if best is None else max(best, sweep)
    return best


def _cylinders(body: adsk.fusion.BRepBody) -> Iterator[RawCylinder]:
    cylinder_type = adsk.core.SurfaceTypes.CylinderSurfaceType
    faces = body.faces
    for i in range(faces.count):
        face = faces.item(i)
        try:
            geom = face.geometry
            if geom.surfaceType != cylinder_type:
                continue
            cylinder = adsk.core.Cylinder.cast(geom)
            point = face.pointOnFace
            ok, normal = face.evaluator.getNormalAtPoint(point)
            if not ok or normal is None:
                continue
            try:
                span = _face_span(face, cylinder.radius)
            except Exception:  # noqa: BLE001
                span = None
            yield RawCylinder(
                origin_cm=_xyz(cylinder.origin),
                axis=_xyz(cylinder.axis),
                radius_cm=cylinder.radius,
                point_cm=_xyz(point),
                normal=_xyz(normal),
                span_rad=span,
            )
        except Exception:
            log.debug("skipping face %d of %s", i, body.name, exc_info=True)


def _fingerprint(body: adsk.fusion.BRepBody, component_id: str) -> dict:
    box = body.boundingBox
    lo, hi = _xyz(box.minPoint), _xyz(box.maxPoint)
    volume = body.volume
    area = body.area
    face_count = body.faces.count
    key = (
        component_id,
        body.name,
        face_count,
        round(volume, 6),
        round(area, 6),
        tuple(round(v, 5) for v in lo + hi),
    )
    holes = _hole_cache.get(key)
    if holes is None:
        holes = holes_from_faces(c.to_mm() for c in _cylinders(body))
        if len(_hole_cache) >= _HOLE_CACHE_LIMIT:
            _hole_cache.clear()
        _hole_cache[key] = holes
    return build_fingerprint(
        bbox_min_cm=lo, bbox_max_cm=hi, volume_cm3=volume, area_cm2=area, face_count=face_count,
        holes=[dict(h) for h in holes],
    )


def _anchor(body: adsk.fusion.BRepBody) -> str | None:
    attr = body.attributes.itemByName(ATTRIBUTE_GROUP, ATTRIBUTE_NAME)
    if attr is None:
        return None
    return attr.value or None


def facts_for(body: adsk.fusion.BRepBody, index: DesignIndex,
              component: adsk.fusion.Component | None = None) -> dict:
    """BodyFacts JSON for a native body."""
    comp = component if component is not None else body.parentComponent
    count, ext = index.component_info(comp)
    return body_facts(
        token=body.entityToken,
        anchor=_anchor(body),
        name=body.name,
        component_name=comp.name,
        component_id=comp.id,
        instance_count=count,
        external=ext,
        fingerprint=_fingerprint(body, comp.id),
    )


# --------------------------------------------------------------------------------------------
# Selection


def _bodies_of(entity) -> Iterator[adsk.fusion.BRepBody]:
    for kind in (adsk.fusion.BRepFace, adsk.fusion.BRepEdge, adsk.fusion.BRepVertex):
        typed = kind.cast(entity)
        if typed is not None:
            yield typed.body
            return
    body = adsk.fusion.BRepBody.cast(entity)
    if body is not None:
        yield body
        return
    occurrence = adsk.fusion.Occurrence.cast(entity)
    component = occurrence.component if occurrence is not None else adsk.fusion.Component.cast(entity)
    if component is None:
        return
    walked = 0
    components = [component]
    nested = component.allOccurrences  # every level below this component
    for i in range(nested.count):
        components.append(nested.item(i).component)
    for comp in components:
        bodies = comp.bRepBodies  # native bodies of the component definition
        for i in range(bodies.count):
            walked += 1
            if walked > _MAX_OCCURRENCE_BODIES:
                return
            yield bodies.item(i)


def selected_bodies(max_bodies: int = MAX_SELECTED_BODIES) -> list[adsk.fusion.BRepBody]:
    selections = adsk.core.Application.get().userInterface.activeSelections
    out: list[adsk.fusion.BRepBody] = []
    tokens: set[str] = set()

    def seen(body: adsk.fusion.BRepBody, token: str) -> bool:
        return token in tokens or any(existing == body for existing in out)

    for i in range(selections.count):
        if len(out) >= max_bodies:
            break
        try:
            entity = selections.item(i).entity
            for candidate in _bodies_of(entity):
                if candidate is None:
                    continue
                body = _native(candidate)
                if not body.isSolid:
                    continue
                token = body.entityToken
                if seen(body, token):
                    continue
                tokens.add(token)
                out.append(body)
                if len(out) >= max_bodies:
                    break
        except Exception:
            log.exception("could not read selection item %d", i)
    return out


# --------------------------------------------------------------------------------------------
# Operations (run through the dispatcher on the main thread)


def op_selection(_payload: dict) -> dict:
    design = active_design()
    if design is None:
        return {"document": None, "selected": []}
    document = _document(design)
    bodies = selected_bodies()
    if not bodies:
        return {"document": document, "selected": []}
    index = DesignIndex(design)
    selected = []
    for body in bodies:
        try:
            selected.append(facts_for(body, index))
        except Exception:
            log.exception("could not read selected body")
    if any(fact["anchor"] for fact in selected):
        owners = _anchor_owner_counts(design)
        for fact in selected:
            fact["anchor_shared"] = bool(fact["anchor"]) and owners.get(fact["anchor"], 0) > 1
    return {"document": document, "selected": selected}


def _anchor_owner_counts(design) -> dict[str, int]:
    """How many live bodies carry each anchor value (a copy-pasted body carries its source's)."""
    counts: dict[str, int] = {}
    for attr in design.findAttributes(ATTRIBUTE_GROUP, ATTRIBUTE_NAME) or []:
        try:
            if attr.parent is None or adsk.fusion.BRepBody.cast(attr.parent) is None or not attr.value:
                continue
            counts[attr.value] = counts.get(attr.value, 0) + 1
        except Exception:
            log.exception("could not read an anchor attribute")
    return counts


def op_scan(_payload: dict) -> dict:
    design = active_design()
    if design is None:
        return {"document": None, "bodies": [], "complete": False}
    document = _document(design)
    index = DesignIndex(design)
    had_errors = False
    try:
        index.prime()
    except Exception:
        log.exception("occurrence index failed")
    bodies: list[dict] = []
    for comp in _all_components(design):
        try:
            comp_bodies = comp.bRepBodies
            n = comp_bodies.count
        except Exception:
            log.exception("could not list bodies of a component")
            had_errors = True
            continue
        for i in range(n):
            try:
                body = comp_bodies.item(i)
                if not body.isSolid:
                    continue
                bodies.append(facts_for(body, index, comp))
            except Exception:
                log.exception("could not read body %d of %s", i, comp.name)
                had_errors = True
    return {"document": document, "bodies": bodies, "complete": scan_complete(document, had_errors)}


def _same_body(a: adsk.fusion.BRepBody, b: adsk.fusion.BRepBody) -> bool:
    if a == b:
        return True
    try:
        return a.entityToken == b.entityToken
    except Exception:  # noqa: BLE001
        return False


def op_tag(payload: dict) -> dict:
    token: str = payload["token"]
    anchor: str = payload["anchor"]
    design = active_design()
    if design is None:
        raise no_design()
    try:
        found = design.findEntityByToken(token) or []
    except Exception:  # noqa: BLE001 - malformed or stale token
        found = []
    body = None
    for entity in found:
        candidate = adsk.fusion.BRepBody.cast(entity)
        if candidate is not None:
            body = _native(candidate)
            break
    if body is None:
        raise not_found()
    index = DesignIndex(design)
    comp = body.parentComponent
    _count, is_external = index.component_info(comp)
    if is_external:
        raise external()

    # Move the anchor: drop it from any other body that already carries it.
    for attr in design.findAttributes(ATTRIBUTE_GROUP, ATTRIBUTE_NAME) or []:
        try:
            if attr.value != anchor:
                continue
            owner = adsk.fusion.BRepBody.cast(attr.parent) if attr.parent is not None else None
            if owner is not None and _same_body(_native(owner), body):
                continue
            attr.deleteMe()
            log.info("moved anchor %s off another body", anchor)
        except Exception:
            log.exception("could not remove anchor %s from its old body", anchor)

    existing = body.attributes.itemByName(ATTRIBUTE_GROUP, ATTRIBUTE_NAME)
    if existing is not None:
        if existing.value != anchor:
            existing.value = anchor
    else:
        body.attributes.add(ATTRIBUTE_GROUP, ATTRIBUTE_NAME, anchor)
    return {"ok": True, "body": facts_for(body, index, comp)}


OPS = {"selection": op_selection, "scan": op_scan, "tag": op_tag}
