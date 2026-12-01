"""Deterministic command grammar.

Covers the commands people actually type in the overlay:

    add 3 m3x12 screws            3 M3 screws that are 12 mm      + 2 m3 nuts and 2 m3 washers
    set m3x12 to 2                now 2 m3x12                       remove m3 nuts
    clear                         undo                              m3x12 button head

Anything it cannot read with certainty returns an error so the caller can fall back to Claude.
It never guesses: unknown words fail the parse.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import ValidationError

from .intent import AddOp, ClearOp, ItemQty, RemoveOp, SetOp, UndoOp
from .spec import FastenerKind, FastenerSpec, Head, canonical_thread, is_metric

IntentT = AddOp | SetOp | RemoveOp | ClearOp | UndoOp


@dataclass(frozen=True)
class ParseResult:
    intent: IntentT | None
    error: str | None = None


_TOKEN = re.compile(
    r"""
    \#?\d+/\d+-\d+          # 1/4-20
  | \#?\d+-\d+              # #4-40, 4-40
  | m\s?\d+(?:\.\d+)?       # m3, m 2.5
  | \d+/\d+                 # 1/2 (imperial length)
  | \d+(?:\.\d+)?           # 12, 2.5
  | [a-z]+                  # words
  | [+,&="=-]               # separators / verbs
    """,
    re.VERBOSE,
)

_NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "sixteen": 16,
    "twenty": 20, "zero": 0, "none": 0,
}
_ADD = {"add", "+", "plus", "need", "use", "put"}
_SET = {"set", "now", "make", "change", "update", "only"}
_REMOVE = {"remove", "delete", "rm", "-", "minus", "drop"}
_SEPARATORS = {"and", ",", "+", "&", "plus"}
_UNITS = {
    "mm": "mm", "millimeter": "mm", "millimeters": "mm", "millimetre": "mm", "millimetres": "mm",
    "cm": "cm", "centimeter": "cm", "centimeters": "cm", "centimetre": "cm", "centimetres": "cm",
    "in": "in", "inch": "in", "inches": "in", '"': "in",
}
_KINDS = {
    "screw": FastenerKind.screw, "screws": FastenerKind.screw, "bolt": FastenerKind.screw,
    "bolts": FastenerKind.screw, "nut": FastenerKind.nut, "nuts": FastenerKind.nut,
    "washer": FastenerKind.washer, "washers": FastenerKind.washer, "insert": FastenerKind.insert,
    "inserts": FastenerKind.insert, "heatset": FastenerKind.insert, "standoff": FastenerKind.standoff,
    "standoffs": FastenerKind.standoff,
}
_HEADS = {
    "socket": Head.socket, "shcs": Head.socket, "cap": Head.socket, "button": Head.button,
    "bhcs": Head.button, "flat": Head.flat, "countersunk": Head.flat, "fhcs": Head.flat,
    "pan": Head.pan, "hex": Head.hex,
}
_FILLER = {
    "that", "are", "is", "long", "length", "of", "the", "with", "head", "headed", "here", "on", "this",
    "these", "for", "please", "it", "them", "holes", "hole", "each", "threaded", "more",
}


def parse(text: str) -> ParseResult:
    tokens = _tokenize(text)
    if not tokens:
        return ParseResult(None, "type a command, e.g. 'add 3 m3x12 screws'")

    if tokens in (["undo"], ["undo", "last"], ["undo", "that"]):
        return ParseResult(UndoOp())
    clear_words = {"clear", "reset", "remove", "delete", "all", "fasteners", "everything"}
    starts_clear = tokens[0] in {"clear", "reset"} or tokens[:2] in (["remove", "all"], ["delete", "all"])
    if starts_clear and all(t in clear_words for t in tokens):
        return ParseResult(ClearOp())

    op = "add"
    rest = tokens
    if tokens[0] in _ADD:
        rest = tokens[1:]
    elif tokens[0] in _SET:
        op, rest = "set", tokens[1:]
    elif tokens[0] in _REMOVE:
        op, rest = "remove", tokens[1:]

    groups = _split_items(rest)
    if not groups:
        return ParseResult(None, "say which fastener, e.g. 'm3x12 screws'")

    items: list[ItemQty] = []
    for group in groups:
        item, error = _parse_item(group, op)
        if error:
            return ParseResult(None, error)
        items.append(item)

    try:
        if op == "add":
            return ParseResult(AddOp(items=items))
        if op == "set":
            if any(i.quantity is None for i in items):
                return ParseResult(None, "say the new quantity, e.g. 'set m3x12 to 2'")
            return ParseResult(SetOp(items=items))
        return ParseResult(RemoveOp(specs=[i.spec for i in items]))
    except ValidationError as exc:  # pragma: no cover - items already validated
        return ParseResult(None, _first_error(exc))


def _tokenize(text: str) -> list[str]:
    cleaned = text.lower().replace("×", " x ").replace("heat-set", "heatset").replace("heat set", "heatset")
    cleaned = re.sub(r"(?<=\d)x(?=\s*\d)", " x ", cleaned)  # m3x12 -> m3 x 12
    tokens = [t.replace(" ", "") for t in _TOKEN.findall(cleaned)]
    # "m" followed by a number word: "m three" -> m3
    merged: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "m" and i + 1 < len(tokens) and tokens[i + 1] in _NUMBER_WORDS and tokens[i + 1] not in {"a", "an"}:
            merged.append(f"m{_NUMBER_WORDS[tokens[i + 1]]}")
            i += 2
            continue
        merged.append(tok)
        i += 1
    return merged


def _split_items(tokens: list[str]) -> list[list[str]]:
    groups: list[list[str]] = [[]]
    for tok in tokens:
        if tok in _SEPARATORS:
            if groups[-1]:
                groups.append([])
            continue
        groups[-1].append(tok)
    return [g for g in groups if g]


def _is_thread(tok: str) -> bool:
    if re.fullmatch(r"m\d+(?:\.\d+)?", tok) or re.fullmatch(r"#?\d+/\d+-\d+", tok):
        return True
    return bool(re.fullmatch(r"#?\d+-\d+", tok))


def _number(tok: str) -> float | None:
    if re.fullmatch(r"\d+(?:\.\d+)?", tok):
        return float(tok)
    if re.fullmatch(r"\d+/\d+", tok):
        num, den = tok.split("/")
        return int(num) / int(den) if int(den) else None
    return None


def _parse_item(tokens: list[str], op: str) -> tuple[ItemQty | None, str | None]:
    qty: int | None = None
    thread: str | None = None
    length: float | None = None
    unit: str | None = None
    kind: FastenerKind | None = None
    head: Head | None = None
    expect_length = False
    expect_qty = False

    for idx, tok in enumerate(tokens):
        nxt = tokens[idx + 1] if idx + 1 < len(tokens) else None
        if _is_thread(tok):
            if thread is not None:
                return None, "one thread size per item; separate items with 'and'"
            try:
                thread = canonical_thread(tok)
            except ValueError as exc:
                return None, str(exc)
            continue
        value = _number(tok)
        if value is None and tok in _NUMBER_WORDS:
            if tok in {"a", "an"} and thread is not None:
                continue  # "an m3 nut" is fine; a stray "a" after the size is filler
            value = float(_NUMBER_WORDS[tok])
        if value is not None:
            if thread is None and not expect_length:
                if qty is not None or value != int(value):
                    return None, f"didn't understand {tok!r}"
                qty = int(value)
            elif expect_qty:
                if value != int(value):
                    return None, f"quantity must be a whole number, got {tok!r}"
                qty = int(value)
                expect_qty = False
            elif expect_length or (nxt in _UNITS) or length is None:
                if length is not None:
                    return None, f"two lengths given ({tok!r})"
                length = value
                expect_length = False
            elif qty is None:
                qty = int(value)
            else:
                return None, f"didn't understand {tok!r}"
            continue
        if tok in {"x", "by"}:
            expect_length = True
            continue
        if tok in {"to", "="}:
            expect_qty = True
            continue
        if tok in _UNITS:
            if length is None or unit is not None:
                return None, f"unit {tok!r} without a length"
            unit = _UNITS[tok]
            continue
        if tok in _KINDS:
            kind = _KINDS[tok]
            continue
        if tok in _HEADS:
            head = _HEADS[tok]
            continue
        if tok in _FILLER:
            continue
        return None, f"didn't understand {tok!r}"

    if thread is None:
        return None, "say a thread size, e.g. M3"
    if kind is None:
        kind = FastenerKind.screw if length is not None or head is not None else None
    if kind is None:
        return None, "say what it is: screw, nut, washer, insert or standoff"

    length_mm: float | None = None
    if length is not None:
        unit = unit or ("mm" if is_metric(thread) else "in")
        length_mm = length * {"mm": 1.0, "cm": 10.0, "in": 25.4}[unit]

    if op == "remove" and qty is not None:
        return None, "remove takes no quantity; use 'set <fastener> to N'"

    try:
        spec = FastenerSpec(kind=kind, thread=thread, length_mm=length_mm, head=head)
    except ValidationError as exc:
        return None, _first_error(exc)
    return ItemQty(spec=spec, quantity=qty), None


def _first_error(exc: ValidationError) -> str:
    message = exc.errors()[0]["msg"]
    return message.removeprefix("Value error, ")
