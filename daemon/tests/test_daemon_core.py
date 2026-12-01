import pytest
from daemon_fakes import DOC_ID, FakeBackend, FakeBridge, FakeTokens, facts, fingerprint, line, tracked
from screwceus_local.backend import BackendError
from screwceus_local.bridge import FusionUnavailable
from screwceus_local.core import CoreError, poll_device_token

M3X12 = "screw:M3:L12:-"
ADD3 = {"op": "add", "items": [{"spec": {"kind": "screw", "thread": "M3", "length_mm": 12}, "quantity": 3}]}


# ---- context ----


async def test_context_selected_body_lines_and_bom(make_core):
    bridge = FakeBridge([facts("t1", "a1", instances=2)])
    bridge.selected = ["t1"]
    core = make_core(bridge, FakeBackend([tracked("a1", [line(M3X12, 4)])]))
    ctx = await core.context()
    assert ctx.service.backend == "ok" and ctx.service.fusion == "ok"
    assert ctx.project.id == 1
    assert ctx.selection.kind == "body"
    body = ctx.selection.body
    assert body.status == "live" and body.lines[0].total == 8 and body.lines[0].instance_count == 2
    assert ctx.bom[0].spec_key == M3X12 and ctx.bom[0].total == 8


async def test_cached_context_and_reconcile_throttle(make_core, clock):
    bridge = FakeBridge([facts("t1", "a1")])
    backend = FakeBackend([tracked("a1", [line(M3X12, 4)])])
    core = make_core(bridge, backend)
    first = await core.context()
    assert bridge.calls == ["selection", "scan"] and len(backend.reconciles) == 1
    bridge.calls.clear()
    cached = await core.context(cached=True)
    assert cached == first and bridge.calls == []  # instant: no bridge, no backend
    await core.context()
    assert bridge.calls == ["selection"] and len(backend.reconciles) == 1  # throttled
    clock.now += 3.1
    await core.context()
    assert bridge.calls[-1] == "scan" and len(backend.reconciles) == 2
    core.hint("saved")
    await core.context()
    assert len(backend.reconciles) == 3  # a hint bypasses the throttle


async def test_hint_activated_drops_cached_context(make_core):
    core = make_core(FakeBridge([facts("t1")]), FakeBackend())
    await core.context()
    core.hint("activated")
    core._refresh_task.cancel()
    assert core._active_key is None


async def test_context_degrades_when_fusion_or_backend_down(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    backend = FakeBackend([tracked("a1", [line(M3X12, 4)])])
    core = make_core(bridge, backend)
    await core.context()
    backend.offline = True
    ctx = await core.context()
    assert ctx.service.backend == "offline" and ctx.project.id == 1 and ctx.bom  # last cached document state
    bridge.error = FusionUnavailable("busy", "Fusion is busy")
    busy = await core.context()
    assert busy.service.fusion == "busy" and busy.document is not None
    bridge.error = FusionUnavailable("unavailable", "Fusion isn't running")
    gone = await core.context()
    assert gone.service.fusion == "unavailable" and gone.document is None


async def test_context_unauthenticated_without_token(make_core):
    core = make_core(FakeBridge([facts("t1")]), FakeBackend(), FakeTokens(None))
    ctx = await core.context()
    assert ctx.service.backend == "unauthenticated"


# ---- preview ----


async def test_preview_uses_cached_selected_holes_without_io(make_core):
    bridge = FakeBridge([facts("t1", fp=fingerprint(holes=((3.4, 6),)))])
    bridge.selected = ["t1"]
    core = make_core(bridge, FakeBackend())
    await core.context()
    bridge.calls.clear()
    p = core.preview("add m3x12")
    assert p.intent.items[0].quantity == 6 and bridge.calls == []


# ---- commit ----


async def test_commit_tags_untagged_body_then_posts(make_core):
    bridge = FakeBridge([facts("t1")])
    bridge.selected = ["t1"]
    backend = FakeBackend()
    core = make_core(bridge, backend)
    result = await core.commit("add 3 m3x12", ADD3)
    assert result.ok and not result.pending
    [payload] = backend.commands
    anchor = payload["body"]["anchor"]
    assert anchor and bridge.bodies["t1"].anchor == anchor
    assert any(c.startswith("tag:t1:") for c in bridge.calls)
    assert payload["document"] == {"cad_system": "fusion", "document_id": DOC_ID, "name": "Drone Frame v14"}
    assert payload["intent"]["items"][0]["quantity"] == 3
    assert payload["holes"] == [{"diameter_mm": 3.4, "count": 4}]
    assert payload["text"] == "add 3 m3x12"


async def test_commit_marks_new_tag_in_cached_scan_without_rescanning(make_core):
    # The scan cached by the previous context shows the body untagged. The commit must not pay for a
    # full rescan, but issues must not treat the freshly tagged body as untagged either.
    bridge = FakeBridge([facts("t1")])
    bridge.selected = ["t1"]
    core = make_core(bridge, FakeBackend())
    await core.context()
    result = await core.commit("add 3 m3x12", ADD3)
    assert result.ok
    tag_at = max(i for i, c in enumerate(bridge.calls) if c.startswith("tag:"))
    assert "scan" not in bridge.calls[tag_at:]
    [state] = core._docs.values()
    assert state.scan.bodies[0].anchor == bridge.bodies["t1"].anchor


async def test_commit_refuses_body_sharing_an_anchor(make_core):
    bridge = FakeBridge([facts("t1", "a1", name="Body1"), facts("t2", "a1", name="Body2")])
    bridge.selected = ["t2"]
    backend = FakeBackend([tracked("a1", [line(M3X12, 4)])])
    core = make_core(bridge, backend)
    result = await core.commit("set m3x12 to 2", None)
    assert not result.ok and "shares this fastener list" in result.message
    assert backend.commands == []


async def test_commit_recounts_unspoken_quantity_for_current_selection(make_core):
    bridge = FakeBridge([facts("t1", "a1")])  # 4 holes of 3.4 mm
    bridge.selected = ["t1"]
    core = make_core(bridge, FakeBackend([tracked("a1")]))
    stale = {"op": "add", "items": [{"spec": {"kind": "screw", "thread": "M3", "length_mm": 12}, "quantity": 2}]}
    assert (await core.commit("add m3x12", stale)).ok  # preview filled 2 from a previously selected body
    assert core.backend.commands[-1]["intent"]["items"][0]["quantity"] == 4
    assert (await core.commit("add 2 m3x12", stale)).ok  # a spoken quantity is kept
    assert core.backend.commands[-1]["intent"]["items"][0]["quantity"] == 2


async def test_queued_command_from_another_sign_in_is_not_replayed(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    backend = FakeBackend([tracked("a1")])
    tokens = FakeTokens("scw_pat_old")
    core = make_core(bridge, backend, tokens)
    backend.offline = True
    assert (await core.commit("add 3 m3x12", ADD3)).pending
    tokens.set("scw_pat_new")
    backend.offline = False
    assert await core.flush_outbox() == 0
    assert backend.commands == [] and core.outbox.pending_count() == 0


async def test_commit_keeps_existing_anchor_and_fills_quantity_from_holes(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    backend = FakeBackend()
    core = make_core(bridge, backend)
    intent = {"op": "add", "items": [{"spec": {"kind": "screw", "thread": "M3", "length_mm": 12}, "quantity": None}]}
    result = await core.commit("add m3x12", intent)
    assert result.ok
    assert backend.commands[0]["body"]["anchor"] == "a1"
    assert backend.commands[0]["intent"]["items"][0]["quantity"] == 4
    assert not any(c.startswith("tag:") for c in bridge.calls)


async def test_commit_parses_text_when_no_intent(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    backend = FakeBackend()
    core = make_core(bridge, backend)
    assert (await core.commit("add 2 m3 nuts")).ok
    assert backend.commands[0]["intent"]["items"][0]["spec"]["kind"] == "nut"
    bad = await core.commit("add fancy things")
    assert not bad.ok and "didn't understand" in bad.message


@pytest.mark.parametrize(
    ("selected", "saved", "message"),
    [
        ([], True, "Select one body"),
        (["t1", "t2"], True, "Select one body"),
        (["t1"], False, "Save the design first"),
        (["ext"], True, "That body is in a referenced design"),
    ],
)
async def test_commit_selection_errors(make_core, selected, saved, message):
    bridge = FakeBridge([facts("t1"), facts("t2", name="Body2"), facts("ext", external=True)], saved=saved)
    bridge.selected = selected
    backend = FakeBackend()
    result = await make_core(bridge, backend).commit("add 3 m3x12", ADD3)
    assert not result.ok and result.message == message
    assert backend.commands == [] and not any(c.startswith("tag:") for c in bridge.calls)


async def test_commit_queues_when_backend_down_and_retry_reuses_capture_id(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    backend = FakeBackend()
    backend.offline = True
    core = make_core(bridge, backend)
    result = await core.commit("add 3 m3x12", ADD3)
    assert result.ok and result.pending
    assert result.context.service.pending_writes == 1 and result.context.service.backend == "offline"
    [queued] = core.outbox.pending()

    assert await core.flush_outbox() == 0  # still down: stays queued
    assert core.outbox.pending_count() == 1

    backend.offline = False
    assert await core.flush_outbox() == 1
    assert backend.commands[0]["capture_id"] == queued["capture_id"]
    assert core.outbox.pending_count() == 0


async def test_new_commit_waits_behind_queued_ones(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    backend = FakeBackend()
    backend.offline = True
    core = make_core(bridge, backend)
    await core.commit("add 3 m3x12", ADD3)
    backend.offline = False
    result = await core.commit("undo")
    assert result.ok and not result.pending
    assert [c["intent"]["op"] for c in backend.commands] == ["add", "undo"]


async def test_outbox_stops_retrying_on_4xx(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    backend = FakeBackend()
    backend.offline = True
    core = make_core(bridge, backend)
    await core.commit("add 3 m3x12", ADD3)
    backend.offline = False
    backend.reject = BackendError(409, "capture_id reused with a different intent")
    await core.flush_outbox()
    assert core.outbox.pending_count() == 0
    assert core.outbox.failed()[0][1].startswith("409")


async def test_commit_unauthenticated(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    backend = FakeBackend()
    backend.unauthenticated = True
    result = await make_core(bridge, backend).commit("add 3 m3x12", ADD3)
    assert not result.ok and "login" in result.message
    assert result.context.service.backend == "unauthenticated"


async def test_undo_sends_undo_command(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    backend = FakeBackend()
    result = await make_core(bridge, backend).undo()
    assert result.ok
    assert backend.commands[0]["intent"] == {"op": "undo"} and backend.commands[0]["body"] is None


# ---- issues ----


async def test_relink_tags_candidate_with_old_anchor(make_core):
    bridge = FakeBridge([facts("cand", component="Bracket (1)")])
    backend = FakeBackend([tracked("old", [line(M3X12, 4)], status="missing")])
    core = make_core(bridge, backend)
    ctx = await core.context()
    [issue] = ctx.issues
    result = await core.issue(issue.id, "relink", "cand")
    assert result.ok and bridge.bodies["cand"].anchor == "old"
    assert (await core.context()).issues == []  # the next context reconciles: revived
    assert backend.bodies["old"].status == "live"


async def test_missing_retire(make_core):
    backend = FakeBackend([tracked("old", [line(M3X12, 4)], status="missing")])
    core = make_core(FakeBridge([]), backend)
    await core.context()
    result = await core.issue("missing:old", "retire", None)
    assert result.ok and backend.retired == ["old"]


async def test_duplicate_copy_and_fresh(make_core, clock):
    bridge = FakeBridge([facts("t1", "a1", name="Body1"), facts("t2", "a1", name="Body2")])
    backend = FakeBackend([tracked("a1", [line(M3X12, 4)])])
    core = make_core(bridge, backend)
    await core.context()
    result = await core.issue("duplicate:a1", "copy", "t2")
    assert result.ok
    new_anchor = bridge.bodies["t2"].anchor
    assert new_anchor not in (None, "a1") and bridge.bodies["t1"].anchor == "a1"
    assert backend.copies == [{"from_anchor": "a1", "to": backend.copies[0]["to"]}]
    assert backend.copies[0]["to"]["anchor"] == new_anchor
    assert (await core.context()).issues == []

    bridge.bodies["t3"] = facts("t3", "a1", name="Body3")
    clock.now += 3.1  # past the reconcile throttle, so the new copy is scanned
    await core.context()  # the overlay shows the new duplicate before James acts on it
    fresh = await core.issue("duplicate:a1", "fresh", "t3")
    assert fresh.ok and bridge.bodies["t3"].anchor not in (None, "a1") and len(backend.copies) == 1


async def test_similar_copy_and_dismiss(make_core):
    bridge = FakeBridge([facts("t1", "a1"), facts("u1", name="Body5"), facts("u2", name="Body6")])
    backend = FakeBackend([tracked("a1", [line(M3X12, 4)])])
    core = make_core(bridge, backend)
    ctx = await core.context()
    first, second = ctx.issues
    assert (await core.issue(first.id, "copy", "u1")).ok
    await core.context()  # pick up the new tag before acting on the next issue
    assert backend.copies[0]["from_anchor"] == "a1"
    dismissed = await core.issue(second.id, "dismiss", None)
    assert dismissed.ok and second.id in core.dismissed and (await core.context()).issues == []


async def test_issue_errors(make_core):
    core = make_core(FakeBridge([facts("t1", "a1"), facts("u1")]), FakeBackend([tracked("a1", [line(M3X12, 4)])]))
    ctx = await core.context()
    assert not (await core.issue("missing:nope", "retire", None)).ok
    assert not (await core.issue(ctx.issues[0].id, "relink", "u1")).ok


async def test_relink_refused_when_original_is_back(make_core, clock):
    bridge = FakeBridge([facts("cand", component="Bracket (1)")])
    backend = FakeBackend([tracked("old", [line(M3X12, 4)], status="missing")])
    core = make_core(bridge, backend)
    [issue] = (await core.context()).issues
    bridge.bodies["orig"] = facts("orig", "old")  # e.g. the delete was undone in Fusion
    result = await core.issue(issue.id, "relink", "cand")
    assert not result.ok and "back" in result.message
    assert bridge.bodies["orig"].anchor == "old" and bridge.bodies["cand"].anchor is None


async def test_bom_reconciles_first(make_core, clock):
    bridge = FakeBridge([])
    backend = FakeBackend([tracked("a1", [line(M3X12, 4)])])
    core = make_core(bridge, backend)
    await core.context()
    clock.now += 3.1
    await core.bom()
    assert backend.bodies["a1"].status == "missing"  # the body is gone from CAD, so it no longer counts


# ---- bom, login ----


async def test_bom(make_core):
    core = make_core(FakeBridge([]), FakeBackend())
    assert (await core.bom())["project"]["id"] == 1
    offline = FakeBackend()
    offline.offline = True
    with pytest.raises(CoreError) as err:
        await make_core(FakeBridge([]), offline).bom()
    assert err.value.status == 503


async def test_poll_device_token():
    class Backend:
        def __init__(self):
            self.calls = 0

        async def device_token(self, code):
            self.calls += 1
            if self.calls < 3:
                raise BackendError(400, "authorization_pending")
            return {"access_token": "scw_pat_x", "token_type": "bearer"}

    async def no_sleep(_):
        pass

    assert await poll_device_token(Backend(), "dev", 2, 600, sleep=no_sleep) == "scw_pat_x"

    class Expired:
        async def device_token(self, code):
            raise BackendError(400, "expired_token")

    assert await poll_device_token(Expired(), "dev", 2, 600, sleep=no_sleep) is None


async def test_drift_fix_refused_after_selection_changes(make_core):
    bridge = FakeBridge([facts("t1", "a1"), facts("t2", "a2", name="Body2")])
    bridge.selected = ["t2"]
    backend = FakeBackend([tracked("a1", [line(M3X12, 4)]), tracked("a2", [line(M3X12, 4)])])
    core = make_core(bridge, backend)
    set2 = {"op": "set", "items": [{"spec": {"kind": "screw", "thread": "M3", "length_mm": 12}, "quantity": 2}]}
    result = await core.commit("set to 2", set2, expected_anchor="a1")  # fix was computed for a1
    assert not result.ok and "selection changed" in result.message
    assert backend.commands == []


async def test_sign_in_change_drops_cached_ledger(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    tokens = FakeTokens("scw_pat_a")
    core = make_core(bridge, FakeBackend([tracked("a1", [line(M3X12, 4)])]), tokens)
    await core.context()  # cached under sign-in A
    calls = len(bridge.calls)
    await core.context(cached=True)
    assert len(bridge.calls) == calls  # served from cache
    tokens.set("scw_pat_b")  # e.g. `screwceus-local login` in another process
    await core.context(cached=True)
    assert len(bridge.calls) > calls  # A's cached ledger was dropped and rebuilt


async def test_stale_similar_copy_refused_after_body_was_tracked(make_core):
    bridge = FakeBridge([facts("t1", "a1"), facts("u1", name="Body5")])
    backend = FakeBackend([tracked("a1", [line(M3X12, 4)])])
    core = make_core(bridge, backend)
    [similar] = (await core.context()).issues
    bridge.selected = ["u1"]
    assert (await core.commit("add 2 m3x12", None)).ok  # u1 gets its own anchor and lines
    own_anchor = bridge.bodies["u1"].anchor
    result = await core.issue(similar.id, "copy", "u1")  # from the overlay's stale issue list
    assert not result.ok and "changed" in result.message
    assert bridge.bodies["u1"].anchor == own_anchor and backend.copies == []
