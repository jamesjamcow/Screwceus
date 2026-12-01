"""Body fingerprints and hole signatures.

A fingerprint is a few numbers that describe a body's shape well enough to recognise a copy,
paste or mirror of it without uploading geometry. Mirror images match on purpose: a mirrored
bracket needs the same fasteners.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

DIAMETER_TOLERANCE_MM = 0.05
RELATIVE_TOLERANCE = 0.01


class HoleGroup(BaseModel):
    """Holes of one diameter on a body. A counterbored hole counts once, at its smallest diameter."""

    model_config = ConfigDict(frozen=True)

    diameter_mm: float = Field(gt=0, lt=1000)
    count: int = Field(ge=1, le=10_000)

    @field_validator("diameter_mm")
    @classmethod
    def _round(cls, value: float) -> float:
        return round(value, 2)


class Fingerprint(BaseModel):
    model_config = ConfigDict(frozen=True)

    bbox_mm: tuple[float, float, float]
    volume_mm3: float = Field(ge=0)
    area_mm2: float = Field(ge=0)
    face_count: int = Field(ge=0)
    holes: tuple[HoleGroup, ...] = ()

    @field_validator("bbox_mm")
    @classmethod
    def _sorted(cls, value: tuple[float, float, float]) -> tuple[float, float, float]:
        a, b, c = sorted(round(v, 3) for v in value)
        return (a, b, c)

    @field_validator("holes")
    @classmethod
    def _sorted_holes(cls, value: tuple[HoleGroup, ...]) -> tuple[HoleGroup, ...]:
        return tuple(sorted(value, key=lambda h: h.diameter_mm))


def holes_equal(a: tuple[HoleGroup, ...] | list[HoleGroup], b: tuple[HoleGroup, ...] | list[HoleGroup]) -> bool:
    sa = sorted(a, key=lambda h: h.diameter_mm)
    sb = sorted(b, key=lambda h: h.diameter_mm)
    if len(sa) != len(sb):
        return False
    return all(
        abs(x.diameter_mm - y.diameter_mm) <= DIAMETER_TOLERANCE_MM and x.count == y.count
        for x, y in zip(sa, sb, strict=True)
    )


def _close(a: float, b: float, absolute: float = 0.05) -> bool:
    return abs(a - b) <= max(absolute, RELATIVE_TOLERANCE * max(abs(a), abs(b)))


def is_match(a: Fingerprint, b: Fingerprint) -> bool:
    """True when two bodies are the same shape (identical, moved, copied or mirrored)."""
    return (
        a.face_count == b.face_count
        and all(_close(x, y) for x, y in zip(a.bbox_mm, b.bbox_mm, strict=True))
        and _close(a.volume_mm3, b.volume_mm3, absolute=0.5)
        and _close(a.area_mm2, b.area_mm2, absolute=0.5)
        and holes_equal(a.holes, b.holes)
    )


def find_matches(target: Fingerprint, candidates: dict[str, Fingerprint]) -> list[str]:
    """Keys of the candidates that match `target`, in insertion order."""
    return [key for key, fp in candidates.items() if is_match(target, fp)]


def describe_holes(holes: tuple[HoleGroup, ...] | list[HoleGroup]) -> str:
    if not holes:
        return "no holes"
    return ", ".join(f"{h.count}×Ø{h.diameter_mm:g}" for h in sorted(holes, key=lambda h: h.diameter_mm))


def hole_drift(
    basis: tuple[HoleGroup, ...] | list[HoleGroup] | None, current: tuple[HoleGroup, ...] | list[HoleGroup]
) -> str | None:
    """Describe how a body's holes changed since a fastener line was logged, or None if unchanged.

    No basis (line logged without a hole scan) means there is nothing to compare.
    """
    if basis is None or holes_equal(basis, current):
        return None
    return f"holes {describe_holes(basis)} → {describe_holes(current)}"
