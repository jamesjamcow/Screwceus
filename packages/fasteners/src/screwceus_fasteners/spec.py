"""Canonical fastener specification.

`FastenerSpec` is the single representation of "which fastener" everywhere in Screwceus.
`spec_key` is derived from it and is the dedupe and BOM rollup key; never store a key that was
not produced by `FastenerSpec.key`.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


class FastenerKind(StrEnum):
    screw = "screw"
    nut = "nut"
    washer = "washer"
    insert = "insert"  # heat-set threaded insert
    standoff = "standoff"


class Head(StrEnum):
    socket = "socket"
    button = "button"
    flat = "flat"
    pan = "pan"
    hex = "hex"


LENGTH_KINDS = frozenset({FastenerKind.screw, FastenerKind.standoff})

_METRIC = re.compile(r"^M(\d+(?:\.\d+)?)$")
_NUMBERED = re.compile(r"^#(\d+)-(\d+)$")
_FRACTIONAL = re.compile(r"^(\d+)/(\d+)-(\d+)$")

# Unified numbered screw sizes: major diameter in inches = 0.060 + 0.013 * n.
_NUMBERED_SIZES = {0, 1, 2, 3, 4, 5, 6, 8, 10, 12}


def canonical_thread(raw: str) -> str:
    """Normalize a thread designation: 'm3' -> 'M3', '4-40' -> '#4-40', '1/4-20' -> '1/4-20'.

    Raises ValueError for anything that is not a recognised metric or unified thread.
    """
    text = raw.strip().upper().replace(" ", "").replace('"', "")
    if m := _METRIC.match(text):
        value = float(m.group(1))
        if not 1.0 <= value <= 64.0:
            raise ValueError(f"unsupported metric thread {raw!r}")
        return f"M{_fmt_number(value)}"
    if not text.startswith("#") and re.match(r"^\d+-\d+$", text):
        text = "#" + text
    if m := _NUMBERED.match(text):
        if int(m.group(1)) not in _NUMBERED_SIZES:
            raise ValueError(f"unsupported numbered thread {raw!r}")
        return f"#{int(m.group(1))}-{int(m.group(2))}"
    if m := _FRACTIONAL.match(text):
        return f"{int(m.group(1))}/{int(m.group(2))}-{int(m.group(3))}"
    raise ValueError(f"unrecognised thread {raw!r}")


def nominal_diameter_mm(thread: str) -> float:
    """Major diameter of a canonical thread, in millimetres."""
    if m := _METRIC.match(thread):
        return float(m.group(1))
    if m := _NUMBERED.match(thread):
        return round((0.060 + 0.013 * int(m.group(1))) * 25.4, 3)
    if m := _FRACTIONAL.match(thread):
        return round(int(m.group(1)) / int(m.group(2)) * 25.4, 3)
    raise ValueError(f"not a canonical thread {thread!r}")


def is_metric(thread: str) -> bool:
    return bool(_METRIC.match(thread))


def _fmt_number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


class FastenerSpec(BaseModel):
    """A canonical fastener. Construct through validation; fields are normalized on the way in."""

    model_config = ConfigDict(frozen=True)

    kind: FastenerKind
    thread: str
    length_mm: float | None = None
    head: Head | None = None

    @field_validator("thread")
    @classmethod
    def _thread(cls, value: str) -> str:
        return canonical_thread(value)

    @field_validator("length_mm")
    @classmethod
    def _length(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if not 0 < value <= 1000:
            raise ValueError("length_mm must be between 0 and 1000")
        return round(float(value), 2)

    @model_validator(mode="after")
    def _kind_rules(self) -> FastenerSpec:
        if self.kind in LENGTH_KINDS and self.length_mm is None:
            raise ValueError(f"a {self.kind.value} needs a length")
        if self.kind not in LENGTH_KINDS and self.length_mm is not None:
            raise ValueError(f"a {self.kind.value} has no length")
        if self.kind is not FastenerKind.screw and self.head is not None:
            raise ValueError("only screws have a head style")
        return self

    @property
    def key(self) -> str:
        """Stable dedupe key, e.g. 'screw:M3:L12:socket'. Derived; never edited."""
        length = f"L{_fmt_number(self.length_mm)}" if self.length_mm is not None else "L-"
        head = self.head.value if self.head else "-"
        return f"{self.kind.value}:{self.thread}:{length}:{head}"

    @property
    def label(self) -> str:
        """Human label, e.g. 'M3×12 socket screw', 'M3 nut'."""
        size = self.thread
        if self.length_mm is not None:
            size = f"{size}×{_fmt_number(self.length_mm)}"
        noun = {
            FastenerKind.screw: "screw",
            FastenerKind.nut: "nut",
            FastenerKind.washer: "washer",
            FastenerKind.insert: "heat-set insert",
            FastenerKind.standoff: "standoff",
        }[self.kind]
        if self.head:
            noun = f"{self.head.value} {noun}"
        return f"{size} {noun}"

    @classmethod
    def from_key(cls, key: str) -> FastenerSpec:
        kind, thread, length, head = key.split(":")
        return cls(
            kind=FastenerKind(kind),
            thread=thread,
            length_mm=None if length == "L-" else float(length[1:]),
            head=None if head == "-" else Head(head),
        )
