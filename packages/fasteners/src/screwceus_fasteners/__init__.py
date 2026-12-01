"""Shared fastener domain for Screwceus: specs, command grammar, sanity checks and fingerprints."""

from .fingerprint import (
    Fingerprint,
    HoleGroup,
    describe_holes,
    find_matches,
    hole_drift,
    holes_equal,
    is_match,
)
from .grammar import ParseResult, parse
from .intent import AddOp, ClearOp, Intent, ItemQty, RemoveOp, SetOp, UndoOp, describe, is_complete
from .sanity import CheckResult, Warning, check, fits, fitting_hole_count, resolve_quantities
from .spec import FastenerKind, FastenerSpec, Head, canonical_thread, nominal_diameter_mm

__all__ = [
    "AddOp", "CheckResult", "ClearOp", "FastenerKind", "FastenerSpec", "Fingerprint", "Head", "HoleGroup",
    "Intent", "ItemQty", "ParseResult", "RemoveOp", "SetOp", "UndoOp", "Warning", "canonical_thread", "check",
    "describe", "describe_holes", "find_matches", "fits", "fitting_hole_count", "hole_drift", "holes_equal",
    "is_complete", "is_match", "nominal_diameter_mm", "parse", "resolve_quantities",
]
