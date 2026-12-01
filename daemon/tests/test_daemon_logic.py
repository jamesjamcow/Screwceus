from daemon_fakes import facts, fingerprint, line, tracked
from screwceus_fasteners import HoleGroup
from screwceus_local.logic import derive_issues, grammar_preview, line_view, reconcile_bodies, selection_view

HOLES4 = [HoleGroup(diameter_mm=3.4, count=4)]
M3X12 = "screw:M3:L12:-"


# ---- preview ----


def test_grammar_preview_ok():
    p = grammar_preview("add 3 m3x12 screws", HOLES4)
    assert p.ok and p.source == "grammar"
    assert p.summary == "+3 M3×12 screw"
    assert p.intent.items[0].quantity == 3
    assert not p.can_ask_claude


def test_grammar_preview_error_offers_claude():
    p = grammar_preview("add some fancy screws m3x12", HOLES4)
    assert not p.ok and p.error == "didn't understand 'some'"
    assert p.can_ask_claude
    assert not grammar_preview("add fancy", HOLES4, claude_available=False).can_ask_claude
    assert not grammar_preview("   ", HOLES4).can_ask_claude


def test_grammar_preview_suggests_mm_for_cm():
    p = grammar_preview("add 3 M3 screws that are 12 cm", [])
    assert p.ok
    assert "length_range" in [w.code for w in p.warnings]
    assert p.suggestion.label == "did you mean M3×12?"
    assert p.suggestion.intent.items[0].spec.length_mm == 12
    assert p.suggestion.summary == "+3 M3×12 screw"


def test_grammar_preview_quantity_from_holes():
    p = grammar_preview("add m3x12", HOLES4)
    assert p.intent.items[0].quantity == 4
    assert [w.code for w in p.warnings] == ["qty_from_holes"]


# ---- lines ----


def test_line_view_drift_fix_when_holes_changed():
    view = line_view(line(M3X12, 4), [HoleGroup(diameter_mm=3.4, count=2)], instance_count=2)
    assert view.total == 8
    assert view.drift == "holes 4×Ø3.4 → 2×Ø3.4"
    assert view.drift_fix.label == "set to 2"
    assert view.drift_fix.intent.op == "set"
    assert view.drift_fix.intent.items[0].quantity == 2
    assert view.drift_fix.intent.items[0].spec.key == M3X12


def test_line_view_no_fix_without_drift_or_fitting_holes():
    assert line_view(line(M3X12, 2), HOLES4, 1).drift_fix is None  # holes unchanged: 2 of 4 is deliberate
    assert line_view(line(M3X12, 2, basis=None), HOLES4, 1).drift is None
    nut = line_view(line("nut:M3:L-:-", 4), [HoleGroup(diameter_mm=3.4, count=2)], 1)
    assert nut.drift is not None and nut.drift_fix is None  # nuts don't go in holes
    gone = line_view(line(M3X12, 4), [], 1)
    assert gone.drift == "holes 4×Ø3.4 → no holes" and gone.drift_fix is None


def test_selection_view_kinds():
    a, b = facts("t1", "a1"), facts("t2")
    rows = {"a1": tracked("a1", [line(M3X12, 3)])}
    assert selection_view([], rows).kind == "none"
    assert selection_view([a, b], rows).kind == "multiple"
    assert selection_view([facts("t3", external=True)], rows).kind == "external"
    view = selection_view([a.model_copy(update={"instance_count": 2})], rows)
    assert view.kind == "body" and view.body.status == "live"
    assert view.body.lines[0].total == 6
    untracked = selection_view([b], rows)
    assert untracked.body.status == "untracked" and untracked.body.lines == []
    assert selection_view([facts("t4", "unknown")], rows).body.status == "untracked"


def test_reconcile_bodies_one_per_anchor():
    bodies = [facts("t1", "a1"), facts("t2", "a1"), facts("t3"), facts("t4", "a2", external=True)]
    assert [b["anchor"] for b in reconcile_bodies(bodies)] == ["a1"]


# ---- issues ----


def test_missing_with_matching_candidate():
    rows = [tracked("old", [line(M3X12, 4)], status="missing")]
    scan = [facts("cand", name="Body1", component="Bracket (1)"), facts("other", fp=fingerprint(volume=99.0))]
    [issue] = derive_issues(scan, rows, set())
    assert issue.id == "missing:old" and issue.kind == "missing" and issue.anchor == "old"
    assert issue.message == "Bracket is gone — 'Bracket (1) · Body1' looks identical"
    assert [(a.action, a.token) for a in issue.actions] == [("relink", "cand"), ("retire", None)]


def test_missing_without_lines_is_not_an_issue():
    assert derive_issues([facts("cand")], [tracked("old", [], status="missing")], set()) == []


def test_duplicate_offers_copy_and_fresh_per_body():
    rows = [tracked("a1", [line(M3X12, 4)])]
    scan = [facts("t1", "a1", name="Body1"), facts("t2", "a1", name="Body2")]
    [issue] = derive_issues(scan, rows, set())
    assert issue.id == "duplicate:a1" and issue.kind == "duplicate"
    assert [(a.action, a.token) for a in issue.actions] == [
        ("copy", "t1"), ("fresh", "t1"), ("copy", "t2"), ("fresh", "t2")
    ]


def test_duplicate_of_untracked_anchor_offers_only_fresh():
    [issue] = derive_issues([facts("t1", "zz"), facts("t2", "zz")], [], set())
    assert {a.action for a in issue.actions} == {"fresh"}


def test_similar_capped_and_dismissable():
    rows = [tracked("a1", [line(M3X12, 4)])]
    scan = [facts("t0", "a1")] + [facts(f"u{i}", name=f"Body{i}") for i in range(7)]
    issues = derive_issues(scan, rows, set())
    assert len(issues) == 5 and all(i.kind == "similar" for i in issues)
    assert [a.action for a in issues[0].actions] == ["copy", "dismiss"]
    assert issues[0].id == "similar:a1:c-Bracket/Body0"
    again = derive_issues(scan, rows, {issues[0].id})
    assert issues[0].id not in [i.id for i in again] and len(again) == 5


def test_similar_skips_missing_candidates_and_lineless_bodies():
    rows = [tracked("gone", [line(M3X12, 4)], status="missing"), tracked("live", [line(M3X12, 4)])]
    issues = derive_issues([facts("u1")], rows, set())
    assert [i.kind for i in issues] == ["missing"]  # u1 is the relink candidate, not "similar"
    assert derive_issues([facts("u1")], [tracked("live", [])], set()) == []


def test_issue_ids_stable_and_dismiss_filters_any_kind():
    rows = [tracked("old", [line(M3X12, 4)], status="missing")]
    first = derive_issues([facts("c")], rows, set())
    assert first == derive_issues([facts("c")], rows, set())
    assert derive_issues([facts("c")], rows, {"missing:old"}) == []
