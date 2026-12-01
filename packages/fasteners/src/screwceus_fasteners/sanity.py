"""Sanity checks that run on every preview: catch "12 cm" screws and threads that don't fit the holes.

Checks never block; they warn, and may offer one alternative intent the overlay accepts with Tab.
"""

from __future__ import annotations

from pydantic import BaseModel

from .fingerprint import HoleGroup
from .intent import AddOp, ClearOp, ItemQty, RemoveOp, SetOp, UndoOp
from .spec import FastenerKind, FastenerSpec, nominal_diameter_mm

IntentT = AddOp | SetOp | RemoveOp | ClearOp | UndoOp

METRIC_SERIES = ["M1.6", "M2", "M2.5", "M3", "M4", "M5", "M6", "M8", "M10", "M12", "M16", "M20"]
_HOLE_CHECKED = {FastenerKind.screw, FastenerKind.insert, FastenerKind.standoff}


class Warning(BaseModel):
    code: str
    message: str


class CheckResult(BaseModel):
    warnings: list[Warning] = []
    suggestion: IntentT | None = None
    suggestion_label: str | None = None


def length_range_mm(spec: FastenerSpec) -> tuple[float, float]:
    d = nominal_diameter_mm(spec.thread)
    return (max(1.0, 0.6 * d), min(500.0, 25.0 * d))


def fits(spec: FastenerSpec, hole_diameter_mm: float) -> bool:
    """Would this fastener go in a hole of this diameter (tapped, clearance, or insert bore)?"""
    d = nominal_diameter_mm(spec.thread)
    if spec.kind is FastenerKind.insert:
        return 1.1 * d <= hole_diameter_mm <= 1.75 * d
    return 0.72 * d <= hole_diameter_mm <= 1.3 * d + 0.3


def fitting_hole_count(spec: FastenerSpec, holes: list[HoleGroup] | tuple[HoleGroup, ...]) -> int:
    if spec.kind not in _HOLE_CHECKED:
        return 0
    return sum(h.count for h in holes if fits(spec, h.diameter_mm))


def resolve_quantities(intent: IntentT, holes: list[HoleGroup] | tuple[HoleGroup, ...]) -> tuple[IntentT, list[Warning]]:
    """Fill missing add quantities: the number of selected holes the fastener fits, else 1."""
    if not isinstance(intent, AddOp) or all(i.quantity is not None for i in intent.items):
        return intent, []
    warnings: list[Warning] = []
    items: list[ItemQty] = []
    for item in intent.items:
        if item.quantity is not None:
            items.append(item)
            continue
        n = fitting_hole_count(item.spec, holes)
        if n:
            warnings.append(Warning(code="qty_from_holes", message=f"{n} from the {item.spec.thread} holes"))
        items.append(ItemQty(spec=item.spec, quantity=n or 1))
    return AddOp(items=items), warnings


def check(intent: IntentT, holes: list[HoleGroup] | tuple[HoleGroup, ...]) -> CheckResult:
    if not isinstance(intent, AddOp | SetOp):
        return CheckResult()
    warnings: list[Warning] = []
    fixed_items: list[ItemQty] = []
    suggestion_parts: list[str] = []

    for item in intent.items:
        spec = item.spec
        replacement = spec

        if spec.length_mm is not None:
            low, high = length_range_mm(spec)
            if not low <= spec.length_mm <= high:
                warnings.append(Warning(code="length_range", message=f"{spec.label} is an unusual length"))
                for factor in (0.1, 10.0):
                    alt = spec.length_mm * factor
                    if low <= alt <= high:
                        replacement = spec.model_copy(update={"length_mm": round(alt, 2)})
                        suggestion_parts.append(f"{spec.thread}×{alt:g}")
                        break

        if holes and spec.kind in _HOLE_CHECKED and not any(fits(spec, h.diameter_mm) for h in holes):
            sizes = ", ".join(f"Ø{h.diameter_mm:g}" for h in holes)
            warnings.append(Warning(code="hole_fit", message=f"{spec.thread} doesn't fit the selected holes ({sizes})"))
            better = _best_thread(spec, holes)
            if better and better != spec.thread:
                replacement = FastenerSpec(
                    kind=replacement.kind, thread=better, length_mm=replacement.length_mm, head=replacement.head
                )
                suggestion_parts.append(better)

        if isinstance(intent, AddOp) and item.quantity is not None and holes:
            n = fitting_hole_count(spec, holes)
            if n and n != item.quantity:
                warnings.append(Warning(code="qty_vs_holes", message=f"{n} matching holes selected, adding {item.quantity}"))

        fixed_items.append(ItemQty(spec=replacement, quantity=item.quantity))

    result = CheckResult(warnings=warnings)
    if suggestion_parts:
        result.suggestion = type(intent)(items=fixed_items)
        result.suggestion_label = "did you mean " + ", ".join(suggestion_parts) + "?"
    return result


def _best_thread(spec: FastenerSpec, holes: list[HoleGroup] | tuple[HoleGroup, ...]) -> str | None:
    """Metric thread whose ideal hole is closest to the most common selected hole."""
    hole = max(holes, key=lambda h: h.count).diameter_mm
    best: tuple[float, str] | None = None
    for thread in METRIC_SERIES:
        candidate = FastenerSpec(
            kind=spec.kind, thread=thread, length_mm=spec.length_mm, head=spec.head
        )
        if not fits(candidate, hole):
            continue
        d = nominal_diameter_mm(thread)
        ideal = 1.5 * d if spec.kind is FastenerKind.insert else 1.1 * d
        score = abs(hole - ideal)
        if best is None or score < best[0]:
            best = (score, thread)
    return best[1] if best else None
