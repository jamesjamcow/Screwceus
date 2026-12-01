"""Pure rules: previews, line drift, the selection view, reconcile payloads and issue derivation.

Nothing here does I/O, so every rule in contract §3 "Reconcile and issues" is unit-testable.
"""

from __future__ import annotations

from collections.abc import Iterable

from screwceus_fasteners import (
    HoleGroup,
    ItemQty,
    SetOp,
    check,
    describe,
    fitting_hole_count,
    hole_drift,
    is_match,
    parse,
    resolve_quantities,
)

from .models import (
    BodyFacts,
    BodyOut,
    DriftFix,
    Issue,
    IssueAction,
    LineOut,
    LineView,
    Preview,
    PreviewWarning,
    SelectedBody,
    SelectionView,
    Suggestion,
)

MAX_SIMILAR = 5


# ---- preview ----


def grammar_preview(text: str, holes: list[HoleGroup], claude_available: bool = True) -> Preview:
    result = parse(text)
    if result.intent is None:
        return Preview(ok=False, error=result.error, can_ask_claude=claude_available and bool(text.strip()))
    return finish_preview(result.intent, holes, "grammar")


def finish_preview(intent, holes: list[HoleGroup], source: str) -> Preview:
    """Shared tail of the grammar and Claude paths: fill quantities from holes, then sanity-check."""
    intent, qty_warnings = resolve_quantities(intent, holes)
    result = check(intent, holes)
    suggestion = None
    if result.suggestion is not None:
        suggestion = Suggestion(
            label=result.suggestion_label or "did you mean this?",
            intent=result.suggestion,
            summary=describe(result.suggestion),
        )
    warnings = [PreviewWarning(code=w.code, message=w.message) for w in [*qty_warnings, *result.warnings]]
    return Preview(
        ok=True, source=source, intent=intent, summary=describe(intent), warnings=warnings, suggestion=suggestion
    )


# ---- lines and selection ----


def line_view(line: LineOut, holes: list[HoleGroup], instance_count: int) -> LineView:
    """Totals are per-body quantity × instances. A drift fix is offered only when the holes changed."""
    drift = hole_drift(line.basis_holes, holes)
    fix = None
    if drift is not None:
        n = fitting_hole_count(line.spec, holes)
        if n > 0 and n != line.quantity:
            fix = DriftFix(label=f"set to {n}", intent=SetOp(items=[ItemQty(spec=line.spec, quantity=n)]))
    return LineView(
        spec_key=line.spec_key,
        label=line.label,
        quantity=line.quantity,
        instance_count=instance_count,
        total=line.quantity * instance_count,
        drift=drift,
        drift_fix=fix,
    )


def selection_view(selected: list[BodyFacts], tracked: dict[str, BodyOut]) -> SelectionView:
    if not selected:
        return SelectionView(kind="none")
    if len(selected) > 1:
        return SelectionView(kind="multiple")
    facts = selected[0]
    if facts.external:
        return SelectionView(kind="external")
    holes = list(facts.fingerprint.holes)
    row = tracked.get(facts.anchor) if facts.anchor else None
    body = SelectedBody(
        token=facts.token,
        anchor=facts.anchor,
        name=facts.name,
        component_name=facts.component_name,
        instance_count=facts.instance_count,
        holes=holes,
        status=row.status if row else "untracked",
        lines=[line_view(line, holes, facts.instance_count) for line in row.lines] if row else [],
    )
    return SelectionView(kind="body", body=body)


# ---- reconcile ----


def reconcile_bodies(bodies: Iterable[BodyFacts]) -> list[dict]:
    """The tagged, non-external bodies present in the scan, one per anchor (first wins)."""
    seen: dict[str, dict] = {}
    for body in bodies:
        if body.anchor and not body.external and body.anchor not in seen:
            seen[body.anchor] = body.body_in()
    return list(seen.values())


def _who(body: BodyFacts) -> str:
    """Names a body unambiguously in an action label: 'Bracket · Body2'."""
    if body.component_name and body.name and body.name != body.component_name:
        return f"{body.component_name} · {body.name}"
    return body.label


def derive_issues(scan: list[BodyFacts], tracked: list[BodyOut], dismissed: set[str]) -> list[Issue]:
    tracked_by_anchor = {b.anchor: b for b in tracked}
    untagged = [b for b in scan if b.anchor is None and not b.external]
    issues: list[Issue] = []

    # missing: a tracked body with lines is gone; offer the look-alike untagged bodies.
    candidate_tokens: set[str] = set()
    for row in tracked:
        if row.status != "missing" or not row.lines:
            continue
        candidates = (
            [b for b in untagged if is_match(b.fingerprint, row.fingerprint)] if row.fingerprint else []
        )
        candidate_tokens.update(b.token for b in candidates)
        if len(candidates) == 1:
            message = f"{row.label} is gone — '{_who(candidates[0])}' looks identical"
        elif candidates:
            message = f"{row.label} is gone — {len(candidates)} bodies look identical"
        else:
            message = f"{row.label} is gone"
        actions = [IssueAction(action="relink", label=f"Relink to {_who(b)}", token=b.token) for b in candidates]
        actions.append(IssueAction(action="retire", label=f"Retire {row.label}", token=None))
        issues.append(Issue(id=f"missing:{row.anchor}", kind="missing", message=message, anchor=row.anchor,
                            actions=actions))

    # duplicate: one anchor on several bodies (copy/paste of a tagged body copies its attribute).
    by_anchor: dict[str, list[BodyFacts]] = {}
    for body in scan:
        if body.anchor and not body.external:
            by_anchor.setdefault(body.anchor, []).append(body)
    for anchor, bodies in by_anchor.items():
        if len(bodies) < 2:
            continue
        row = tracked_by_anchor.get(anchor)
        can_copy = row is not None and bool(row.lines)
        actions: list[IssueAction] = []
        for body in bodies:
            if can_copy:
                actions.append(IssueAction(action="copy", label=f"Copy fasteners to {_who(body)}", token=body.token))
            actions.append(IssueAction(action="fresh", label=f"Start {_who(body)} empty", token=body.token))
        label = row.label if row else bodies[0].label
        issues.append(Issue(id=f"duplicate:{anchor}", kind="duplicate",
                            message=f"{len(bodies)} bodies share {label}'s fastener list", anchor=anchor,
                            actions=actions))

    # similar: an untagged body looks like a live tracked body with lines.
    live = [r for r in tracked if r.status == "live" and r.lines and r.fingerprint]
    similar: list[Issue] = []
    for body in untagged:
        if body.token in candidate_tokens:
            continue
        match = next((r for r in live if is_match(body.fingerprint, r.fingerprint)), None)
        if match is None:
            continue
        issue_id = f"similar:{match.anchor}:{body.component_id}/{body.name}"
        if issue_id in dismissed:
            continue
        similar.append(Issue(
            id=issue_id, kind="similar", anchor=match.anchor,
            message=f"{_who(body)} looks like {match.label}",
            actions=[
                IssueAction(action="copy", label=f"Copy {match.label}'s fasteners", token=body.token),
                IssueAction(action="dismiss", label="Dismiss", token=None),
            ],
        ))
        if len(similar) == MAX_SIMILAR:
            break

    return [i for i in issues if i.id not in dismissed] + similar
