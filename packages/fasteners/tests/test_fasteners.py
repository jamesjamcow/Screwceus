import pytest
from pydantic import ValidationError
from screwceus_fasteners import (
    AddOp,
    ClearOp,
    FastenerKind,
    FastenerSpec,
    Fingerprint,
    Head,
    HoleGroup,
    RemoveOp,
    SetOp,
    UndoOp,
    check,
    describe,
    find_matches,
    hole_drift,
    parse,
    resolve_quantities,
)

M3X12 = "screw:M3:L12:-"


@pytest.mark.parametrize(
    ("text", "op", "keys", "qtys"),
    [
        ("add 3 m3x12 screws", "add", [M3X12], [3]),
        ("Add 3 M3 screws that are 12mm", "add", [M3X12], [3]),
        ("3 m3 x 12", "add", [M3X12], [3]),
        ("three m three by twelve screws", "add", [M3X12], [3]),
        ("+2 m3 nuts and 2 m3 washers", "add", ["nut:M3:L-:-", "washer:M3:L-:-"], [2, 2]),
        ("add m3x12 button head", "add", ["screw:M3:L12:button"], [None]),
        ("add 4 m2.5x6 shcs", "add", ["screw:M2.5:L6:socket"], [4]),
        ("add 2 m3 heat-set inserts", "add", ["insert:M3:L-:-"], [2]),
        ("add 4 m3x10 standoffs", "add", ["standoff:M3:L10:-"], [4]),
        ("add 2 4-40 x 1/4\" screws", "add", ["screw:#4-40:L6.35:-"], [2]),
        ("add 2 1/4-20 x 1 inch bolts", "add", ["screw:1/4-20:L25.4:-"], [2]),
        ("add an m3 nut", "add", ["nut:M3:L-:-"], [1]),
        ("add 3 M3 screws that are 12 cm", "add", ["screw:M3:L120:-"], [3]),
        ("set m3x12 to 2", "set", [M3X12], [2]),
        ("now 2 m3x12", "set", [M3X12], [2]),
        ("set m3x12 0", "set", [M3X12], [0]),
        ("remove m3 nuts", "remove", ["nut:M3:L-:-"], None),
    ],
)
def test_grammar_corpus(text, op, keys, qtys):
    result = parse(text)
    assert result.error is None, result.error
    assert result.intent.op == op
    if op == "remove":
        assert [s.key for s in result.intent.specs] == keys
    else:
        assert [i.spec.key for i in result.intent.items] == keys
        assert [i.quantity for i in result.intent.items] == qtys


@pytest.mark.parametrize("text", ["undo", "undo last"])
def test_undo(text):
    assert isinstance(parse(text).intent, UndoOp)


@pytest.mark.parametrize("text", ["clear", "clear all", "remove all"])
def test_clear(text):
    assert isinstance(parse(text).intent, ClearOp)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "add 3 m3 screws",  # screw without a length
        "add 3 screws",  # no thread
        "add 3 m3",  # no kind and no length
        "add some fancy screws m3x12",  # unknown word
        "set m3x12",  # set without a quantity
        "remove 2 m3 nuts",  # remove takes no quantity
        "add 2 m3 nuts 12mm",  # nut with a length
        "add 3 m99x12",  # unsupported thread
    ],
)
def test_grammar_rejects(text):
    result = parse(text)
    assert result.intent is None
    assert result.error


def test_spec_key_roundtrip_and_label():
    spec = FastenerSpec(kind=FastenerKind.screw, thread="m3", length_mm=12, head=Head.socket)
    assert spec.key == "screw:M3:L12:socket"
    assert FastenerSpec.from_key(spec.key) == spec
    assert spec.label == "M3×12 socket screw"
    assert FastenerSpec(kind=FastenerKind.nut, thread="M3").label == "M3 nut"


def test_spec_rules():
    with pytest.raises(ValidationError):
        FastenerSpec(kind=FastenerKind.nut, thread="M3", length_mm=5)
    with pytest.raises(ValidationError):
        FastenerSpec(kind=FastenerKind.screw, thread="M3")
    with pytest.raises(ValidationError):
        FastenerSpec(kind=FastenerKind.nut, thread="M3", head=Head.hex)


HOLES_3X_M3 = [HoleGroup(diameter_mm=3.4, count=3)]


def test_twelve_cm_suggests_twelve_mm():
    intent = parse("add 3 M3 screws that are 12 cm").intent
    result = check(intent, HOLES_3X_M3)
    assert any(w.code == "length_range" for w in result.warnings)
    assert result.suggestion.items[0].spec.key == M3X12
    assert result.suggestion_label == "did you mean M3×12?"


def test_wrong_thread_for_holes_suggests_fit():
    intent = parse("add 3 m8x12 screws").intent
    result = check(intent, HOLES_3X_M3)
    assert any(w.code == "hole_fit" for w in result.warnings)
    assert result.suggestion.items[0].spec.thread == "M3"


def test_quantity_mismatch_warns_only():
    result = check(parse("add 2 m3x12").intent, HOLES_3X_M3)
    assert [w.code for w in result.warnings] == ["qty_vs_holes"]
    assert result.suggestion is None


def test_clean_command_has_no_warnings():
    assert check(parse("add 3 m3x12").intent, HOLES_3X_M3).warnings == []
    assert check(parse("add 3 m3x12").intent, []).warnings == []


def test_resolve_quantity_from_holes():
    intent, warnings = resolve_quantities(parse("add m3x12").intent, HOLES_3X_M3)
    assert intent.items[0].quantity == 3
    assert warnings[0].code == "qty_from_holes"
    intent, _ = resolve_quantities(parse("add m3x12").intent, [])
    assert intent.items[0].quantity == 1


def test_describe():
    assert describe(parse("add 3 m3x12").intent) == "+3 M3×12 screw"
    assert describe(parse("set m3x12 to 2").intent) == "M3×12 screw → 2"
    assert isinstance(parse("remove m3x12").intent, RemoveOp)
    assert isinstance(parse("now 1 m3 nut").intent, SetOp)
    assert isinstance(parse("add 1 m3 nut").intent, AddOp)


def _fp(**overrides):
    base = {"bbox_mm": (40, 20, 5), "volume_mm3": 3500.0, "area_mm2": 2200.0, "face_count": 18, "holes": HOLES_3X_M3}
    base.update(overrides)
    return Fingerprint(**base)


def test_fingerprint_match_ignores_orientation():
    assert find_matches(_fp(), {"a": _fp(bbox_mm=(5, 40, 20)), "b": _fp(face_count=19)}) == ["a"]


def test_fingerprint_rejects_changed_holes():
    assert find_matches(_fp(), {"a": _fp(holes=[HoleGroup(diameter_mm=3.4, count=2)])}) == []


def test_hole_drift():
    assert hole_drift(HOLES_3X_M3, HOLES_3X_M3) is None
    assert hole_drift(None, HOLES_3X_M3) is None
    assert hole_drift(HOLES_3X_M3, [HoleGroup(diameter_mm=3.4, count=2)]) == "holes 3×Ø3.4 → 2×Ø3.4"
