"""Assemble contract JSON (Fingerprint, BodyFacts, DocumentInfo) from raw Fusion numbers.

Fusion's internal length unit is cm. Lengths are ×10, areas ×100 and volumes ×1000 to get mm.
The output mirrors ``screwceus_fasteners.fingerprint`` ``model_dump(mode="json")``: bbox sorted
and rounded to 3 decimals, holes sorted by diameter.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .holes import CylinderFace, holes_from_faces

CM_TO_MM = 10.0

Vec = tuple[float, float, float]


@dataclass(frozen=True)
class RawCylinder:
    """A cylindrical face as Fusion reports it, lengths in cm."""

    origin_cm: Vec
    axis: Vec
    radius_cm: float
    point_cm: Vec
    normal: Vec
    span_rad: float | None = None

    def to_mm(self) -> CylinderFace:
        return CylinderFace(
            origin=_scale(self.origin_cm, CM_TO_MM),
            axis=self.axis,
            radius=self.radius_cm * CM_TO_MM,
            point=_scale(self.point_cm, CM_TO_MM),
            normal=self.normal,
            span_rad=self.span_rad,
        )


def _scale(v: Vec, s: float) -> Vec:
    return (v[0] * s, v[1] * s, v[2] * s)


def _finite_nonneg(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return abs(value)


def bbox_mm(min_cm: Sequence[float], max_cm: Sequence[float]) -> list[float]:
    extents = sorted(round(_finite_nonneg(hi - lo) * CM_TO_MM, 3) for lo, hi in zip(min_cm, max_cm, strict=True))
    return extents


def build_fingerprint(
    *,
    bbox_min_cm: Sequence[float],
    bbox_max_cm: Sequence[float],
    volume_cm3: float,
    area_cm2: float,
    face_count: int,
    cylinders: Iterable[RawCylinder] = (),
    holes: list[dict] | None = None,
) -> dict:
    """Fingerprint JSON. Pass ``holes`` to reuse a cached hole list instead of ``cylinders``."""
    if holes is None:
        holes = holes_from_faces(c.to_mm() for c in cylinders)
    return {
        "bbox_mm": bbox_mm(bbox_min_cm, bbox_max_cm),
        "volume_mm3": round(_finite_nonneg(volume_cm3) * CM_TO_MM**3, 3),
        "area_mm2": round(_finite_nonneg(area_cm2) * CM_TO_MM**2, 3),
        "face_count": max(0, int(face_count)),
        "holes": holes,
    }


def body_facts(
    *,
    token: str,
    anchor: str | None,
    name: str,
    component_name: str,
    component_id: str,
    instance_count: int,
    external: bool,
    fingerprint: dict,
) -> dict:
    return {
        "token": token,
        "anchor": anchor or None,
        "name": name,
        "component_name": component_name,
        "component_id": component_id,
        "instance_count": max(1, int(instance_count)),
        "external": bool(external),
        "fingerprint": fingerprint,
    }


def document_info(*, document_id: str | None, name: str, timeline_at_end: bool) -> dict:
    return {
        "cad_system": "fusion",
        "document_id": document_id or None,
        "name": name,
        "timeline_at_end": bool(timeline_at_end),
    }


def scan_complete(document: dict | None, had_errors: bool) -> bool:
    """``complete`` per contract: saved document, timeline at the end, no per-body errors."""
    return bool(
        document is not None
        and document.get("document_id")
        and document.get("timeline_at_end")
        and not had_errors
    )


def timeline_at_end(*, is_direct: bool, marker_position: int | None, count: int | None) -> bool:
    if is_direct:
        return True
    if marker_position is None or count is None:
        return False
    return marker_position == count
