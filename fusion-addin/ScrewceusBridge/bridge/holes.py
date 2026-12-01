"""Hole detection from raw cylinder facts (docs/contracts.md, section 1, "Hole rules").

Pure geometry: the Fusion layer only extracts numbers (radius, axis, a point on the face and
the face normal there) and this module decides what counts as a hole.

1. A hole is a cylindrical face whose normal points toward its axis (concave).
2. Coaxial concave faces count as one hole, at the smallest diameter (counterbores, split faces).
3. Holes are grouped by diameter rounded to 0.05 mm.

Extra filter (not in the contract text yet): when the Fusion layer can measure how far a face
wraps around its axis (``span_rad``), a coaxial group only counts as a hole when its
smallest-diameter faces wrap at least ``MIN_HOLE_SPAN_RAD``. This keeps concave fillets (a
quarter cylinder) and slot ends (a half cylinder) out of the hole list. Faces with an unknown
span (``None``) are counted, which is the plain contract behaviour.

All lengths here are millimetres.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

Vec = tuple[float, float, float]

DIAMETER_STEP_MM = 0.05
COAXIAL_DISTANCE_TOL_MM = 0.01
PARALLEL_TOL = 1e-6  # 1 - |cos(angle between axes)|
SAME_RADIUS_TOL_MM = 0.005
MIN_HOLE_SPAN_RAD = 1.5 * math.pi
MAX_DIAMETER_MM = 1000.0  # HoleGroup.diameter_mm must be < 1000
MAX_GROUP_COUNT = 10_000  # HoleGroup.count must be <= 10000


@dataclass(frozen=True)
class CylinderFace:
    """One cylindrical face. ``normal`` is the face normal at ``point`` (outward from the solid)."""

    origin: Vec
    axis: Vec
    radius: float
    point: Vec
    normal: Vec
    span_rad: float | None = None


def _sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _scale(a: Vec, s: float) -> Vec:
    return (a[0] * s, a[1] * s, a[2] * s)


def _unit(a: Vec) -> Vec | None:
    length = math.sqrt(_dot(a, a))
    if length < 1e-12 or not math.isfinite(length):
        return None
    return _scale(a, 1.0 / length)


def _radial(point: Vec, origin: Vec, axis_unit: Vec) -> Vec:
    """Component of ``point - origin`` perpendicular to the axis."""
    rel = _sub(point, origin)
    return _sub(rel, _scale(axis_unit, _dot(rel, axis_unit)))


def is_concave(face: CylinderFace) -> bool:
    """True when the face normal points toward the cylinder axis (the inside of a hole)."""
    axis = _unit(face.axis)
    normal = _unit(face.normal)
    if axis is None or normal is None:
        return False
    radial = _unit(_radial(face.point, face.origin, axis))
    if radial is None:  # point on the axis: degenerate, cannot decide
        return False
    return _dot(normal, radial) < -0.5


def are_coaxial(a: CylinderFace, b: CylinderFace, tol_mm: float = COAXIAL_DISTANCE_TOL_MM) -> bool:
    """True when both cylinders share an axis line (parallel axes, origin within ``tol_mm``)."""
    ua = _unit(a.axis)
    ub = _unit(b.axis)
    if ua is None or ub is None:
        return False
    if 1.0 - abs(_dot(ua, ub)) > PARALLEL_TOL:
        return False
    offset = _radial(b.origin, a.origin, ua)
    return math.sqrt(_dot(offset, offset)) <= tol_mm


def _wraps_enough(faces: list[CylinderFace]) -> bool:
    smallest = min(f.radius for f in faces)
    level = [f for f in faces if f.radius - smallest <= SAME_RADIUS_TOL_MM]
    spans = [f.span_rad for f in level]
    if any(s is None for s in spans):
        return True
    return sum(s for s in spans if s is not None) >= MIN_HOLE_SPAN_RAD - 1e-6


def hole_diameters(faces: Iterable[CylinderFace]) -> list[float]:
    """Diameters (mm) of the holes among ``faces``, one per coaxial group, unrounded."""
    concave = [f for f in faces if f.radius > 0 and math.isfinite(f.radius) and is_concave(f)]
    groups: list[list[CylinderFace]] = []
    for face in concave:
        for group in groups:
            if are_coaxial(group[0], face):
                group.append(face)
                break
        else:
            groups.append([face])
    return [2.0 * min(f.radius for f in group) for group in groups if _wraps_enough(group)]


def round_diameter(diameter_mm: float) -> float:
    """Round to the nearest 0.05 mm (half up), cleaned to 2 decimals."""
    steps = math.floor(diameter_mm / DIAMETER_STEP_MM + 0.5)
    return round(steps * DIAMETER_STEP_MM, 2)


def group_holes(diameters: Iterable[float]) -> list[dict]:
    """HoleGroup JSON list (``{"diameter_mm", "count"}``), sorted by diameter."""
    counts: dict[float, int] = {}
    for d in diameters:
        rounded = round_diameter(d)
        if rounded <= 0 or rounded >= MAX_DIAMETER_MM:
            continue
        counts[rounded] = counts.get(rounded, 0) + 1
    return [
        {"diameter_mm": d, "count": min(counts[d], MAX_GROUP_COUNT)} for d in sorted(counts)
    ]


def holes_from_faces(faces: Iterable[CylinderFace]) -> list[dict]:
    return group_holes(hole_diameters(faces))
