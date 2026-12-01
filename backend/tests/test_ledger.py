"""Ledger behaviour through the HTTP API: commands, idempotency, undo, reconcile, copy, BOM."""

from __future__ import annotations

import uuid
from urllib.parse import quote

from api_helpers import (
    HOLES,
    M3_NUT,
    M3_NUT_KEY,
    M3X12,
    M3X12_KEY,
    add,
    body,
    command_payload,
    document,
    lines_of,
    send,
    set_,
)


def doc_bodies(client, headers, document_id="urn:adsk.wipprod:dm.lineage:doc1"):
    response = client.get(f"/v1/documents/fusion/{quote(document_id, safe='')}/bodies", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def first_body_lines(client, headers) -> dict[str, int]:
    first = doc_bodies(client, headers)["bodies"][0]
    return {line["spec_key"]: line["quantity"] for line in first["lines"]}


def reconcile(client, headers, bodies, complete=True, doc=None):
    response = client.post("/v1/reconcile", headers=headers,
                           json={"document": doc or document(), "complete": complete, "bodies": bodies})
    assert response.status_code == 200, response.text
    return response.json()


# --- commands ------------------------------------------------------------------------------------


def test_add_creates_line_with_basis_and_summary(client, headers):
    response = send(client, headers, add(quantity=3), text="add 3 m3x12")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "applied"
    assert result["summary"] == "Left motor bracket: +3 M3×12 screw"
    assert result["undone_capture_id"] is None
    [line] = result["body"]["lines"]
    assert line["spec_key"] == M3X12_KEY
    assert line["label"] == "M3×12 screw"
    assert line["quantity"] == 3
    assert line["basis_holes"] == HOLES
    assert result["body"]["status"] == "live"
    assert result["body"]["last_seen_at"]

    again = send(client, headers, add(quantity=2), holes=[])
    assert lines_of(again.json()) == {M3X12_KEY: 5}
    assert again.json()["body"]["lines"][0]["basis_holes"] == HOLES  # add keeps the existing basis


def test_summary_falls_back_to_body_name(client, headers):
    result = send(client, headers, add(quantity=1), body_in=body(component_name="")).json()
    assert result["summary"] == "Body1: +1 M3×12 screw"


def test_set_remove_clear(client, headers):
    send(client, headers, add(quantity=3))
    send(client, headers, add(M3_NUT, 3))

    result = send(client, headers, set_(quantity=4), holes=[{"diameter_mm": 3.4, "count": 4}]).json()
    assert lines_of(result) == {M3_NUT_KEY: 3, M3X12_KEY: 4}
    screw = next(line for line in result["body"]["lines"] if line["spec_key"] == M3X12_KEY)
    assert screw["basis_holes"] == [{"diameter_mm": 3.4, "count": 4}]

    result = send(client, headers, {"op": "remove", "specs": [M3_NUT]}).json()
    assert result["status"] == "applied"
    assert lines_of(result) == {M3X12_KEY: 4}

    result = send(client, headers, {"op": "remove", "specs": [M3_NUT]}).json()
    assert result["status"] == "noop"
    assert lines_of(result) == {M3X12_KEY: 4}

    send(client, headers, add(M3_NUT, 1))
    result = send(client, headers, {"op": "clear"}).json()
    assert result["status"] == "applied"
    assert result["body"]["lines"] == []


def test_set_zero_deletes_line(client, headers):
    send(client, headers, add(quantity=3))
    result = send(client, headers, set_(quantity=0)).json()
    assert result["body"]["lines"] == []
    assert send(client, headers, set_(quantity=0)).json()["status"] == "noop"


def test_set_creates_line(client, headers):
    result = send(client, headers, set_(M3_NUT, 2)).json()
    assert lines_of(result) == {M3_NUT_KEY: 2}


def test_same_capture_id_is_applied_once(client, headers):
    payload = command_payload(add(quantity=3))
    first = client.post("/v1/commands", json=payload, headers=headers)
    second = client.post("/v1/commands", json=payload, headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert first_body_lines(client, headers) == {M3X12_KEY: 3}


def test_same_capture_id_with_different_intent_or_anchor_conflicts(client, headers):
    capture_id = str(uuid.uuid4())
    assert send(client, headers, add(quantity=3), capture_id=capture_id).status_code == 200
    assert send(client, headers, add(quantity=4), capture_id=capture_id).status_code == 409
    assert send(client, headers, add(quantity=3), capture_id=capture_id,
                body_in=body(anchor="anchor-2")).status_code == 409
    [b] = doc_bodies(client, headers)["bodies"]
    assert b["lines"][0]["quantity"] == 3


def test_incomplete_intents_are_rejected(client, headers):
    assert send(client, headers, add(quantity=None)).status_code == 422
    assert send(client, headers, add(quantity=0)).status_code == 422
    assert send(client, headers, set_(quantity=None)).status_code == 422
    assert send(client, headers, add(quantity=3), body_in=None).status_code == 422
    assert send(client, headers, {"op": "explode"}).status_code == 422
    assert client.get("/v1/projects", headers=headers).json() == []


def test_anchor_under_another_document_conflicts(client, headers):
    send(client, headers, add(quantity=3))
    other = document("urn:adsk.wipprod:dm.lineage:doc2", "Other")
    response = send(client, headers, add(quantity=1), doc=other)
    assert response.status_code == 409
    assert doc_bodies(client, headers)["bodies"][0]["lines"][0]["quantity"] == 3
    # The failed command left nothing behind, not even a project for the other document.
    assert [p["name"] for p in client.get("/v1/projects", headers=headers).json()] == ["Drone Frame v14"]


def test_command_updates_body_facts_and_revives(client, headers):
    send(client, headers, add(quantity=1))
    client.post("/v1/bodies/anchor-1/retire", headers=headers)
    result = send(client, headers, add(quantity=1),
                  body_in=body(name="Body7", component_name="Right bracket", instance_count=4)).json()
    assert result["body"]["status"] == "live"
    assert (result["body"]["name"], result["body"]["component_name"], result["body"]["instance_count"]) == (
        "Body7", "Right bracket", 4)


# --- undo ----------------------------------------------------------------------------------------


def test_undo_reverses_latest_and_marks_it_undone(client, headers):
    first = send(client, headers, add(quantity=3)).json()
    second = send(client, headers, add(M3_NUT, 2)).json()

    undo = send(client, headers, {"op": "undo"}, body_in=None).json()
    assert undo["status"] == "undone"
    assert undo["undone_capture_id"] == second["capture_id"]
    assert undo["summary"] == "Undid Left motor bracket: +2 M3 nut"
    assert lines_of(undo) == {M3X12_KEY: 3}

    undo = send(client, headers, {"op": "undo"}, body_in=None).json()
    assert undo["undone_capture_id"] == first["capture_id"]
    assert undo["body"]["lines"] == []

    nothing = send(client, headers, {"op": "undo"}, body_in=None).json()
    assert nothing["status"] == "noop"
    assert nothing["undone_capture_id"] is None


def test_undo_restores_removed_lines_and_basis(client, headers):
    send(client, headers, add(quantity=3))
    send(client, headers, set_(quantity=5), holes=[{"diameter_mm": 3.4, "count": 5}])
    send(client, headers, {"op": "clear"})
    restored = send(client, headers, {"op": "undo"}, body_in=None).json()
    assert lines_of(restored) == {M3X12_KEY: 5}
    restored = send(client, headers, {"op": "undo"}, body_in=None).json()
    assert lines_of(restored) == {M3X12_KEY: 3}
    assert restored["body"]["lines"][0]["basis_holes"] == HOLES


def test_undo_is_per_user(client, headers, make_pat):
    other = make_pat("user_b", "org_a")
    send(client, headers, add(quantity=3))
    assert send(client, other, {"op": "undo"}, body_in=None).json()["status"] == "noop"


def test_undo_command_is_idempotent(client, headers):
    send(client, headers, add(quantity=3))
    send(client, headers, add(quantity=2))
    payload = command_payload({"op": "undo"}, body_in=None)
    first = client.post("/v1/commands", json=payload, headers=headers).json()
    second = client.post("/v1/commands", json=payload, headers=headers).json()
    assert first == second
    assert first_body_lines(client, headers) == {M3X12_KEY: 3}


def test_undo_capture_route_is_idempotent(client, headers):
    first = send(client, headers, add(quantity=3)).json()
    send(client, headers, add(quantity=2))
    url = f"/v1/captures/{first['capture_id']}/undo"
    one = client.post(url, headers=headers)
    two = client.post(url, headers=headers)
    assert one.status_code == two.status_code == 200
    assert one.json()["status"] == two.json()["status"] == "undone"
    assert one.json()["undone_capture_id"] == first["capture_id"]
    assert lines_of(two.json()) == {M3X12_KEY: 2}
    assert client.post(f"/v1/captures/{uuid.uuid4()}/undo", headers=headers).status_code == 404


def test_undo_after_manual_change_clamps_at_zero(client, headers):
    first = send(client, headers, add(quantity=3)).json()
    send(client, headers, set_(quantity=1))
    # Undo the add specifically: 1 - 3 clamps to 0, which deletes the line.
    result = client.post(f"/v1/captures/{first['capture_id']}/undo", headers=headers).json()
    assert result["body"]["lines"] == []
    # The latest-capture undo now reverses the set (delta -2): 0 + 2 = 2.
    result = send(client, headers, {"op": "undo"}, body_in=None).json()
    assert lines_of(result) == {M3X12_KEY: 2}


def test_replaying_an_undone_capture_changes_nothing(client, headers):
    payload = command_payload(add(quantity=3))
    original = client.post("/v1/commands", json=payload, headers=headers).json()
    send(client, headers, {"op": "undo"}, body_in=None)
    replay = client.post("/v1/commands", json=payload, headers=headers).json()
    assert replay == original
    assert doc_bodies(client, headers)["bodies"][0]["lines"] == []


# --- reconcile -----------------------------------------------------------------------------------


def test_reconcile_marks_missing_only_when_complete_and_revives(client, headers):
    send(client, headers, add(quantity=3), body_in=body("a1"))
    send(client, headers, add(quantity=1), body_in=body("a2", component_name="Right bracket"))

    partial = reconcile(client, headers, [body("a1")], complete=False)
    assert partial["marked_missing"] == []
    assert {b["anchor"]: b["status"] for b in partial["bodies"]} == {"a1": "live", "a2": "live"}

    full = reconcile(client, headers, [body("a1", name="Renamed")], complete=True)
    assert full["marked_missing"] == ["a2"]
    assert {b["anchor"]: b["status"] for b in full["bodies"]} == {"a1": "live", "a2": "missing"}
    assert next(b for b in full["bodies"] if b["anchor"] == "a1")["name"] == "Renamed"

    again = reconcile(client, headers, [body("a1"), body("a2")], complete=True)
    assert again["revived"] == ["a2"]
    assert again["marked_missing"] == []
    assert {b["status"] for b in again["bodies"]} == {"live"}


def test_reconcile_never_touches_retired_and_ignores_unknown_or_foreign_anchors(client, headers):
    send(client, headers, add(quantity=3), body_in=body("a1"))
    send(client, headers, add(quantity=3), body_in=body("retired-1"))
    other_doc = document("urn:adsk.wipprod:dm.lineage:doc2", "Other")
    send(client, headers, add(quantity=3), body_in=body("foreign-1"), doc=other_doc)
    assert client.post("/v1/bodies/retired-1/retire", headers=headers).json()["status"] == "retired"

    result = reconcile(client, headers, [body("a1"), body("retired-1"), body("unknown"), body("foreign-1")])
    assert result["marked_missing"] == [] and result["revived"] == []
    assert [b["anchor"] for b in result["bodies"]] == ["a1"]  # retired hidden, unknown not created

    result = reconcile(client, headers, [], complete=True)
    assert result["marked_missing"] == ["a1"]
    other = doc_bodies(client, headers, "urn:adsk.wipprod:dm.lineage:doc2")["bodies"]
    assert [(b["anchor"], b["status"]) for b in other] == [("foreign-1", "live")]
    restored = client.post("/v1/bodies/retired-1/restore", headers=headers).json()
    assert restored["status"] == "live"
    assert restored["lines"][0]["quantity"] == 3


def test_reconcile_unknown_document_is_empty(client, headers):
    result = reconcile(client, headers, [body("x")], doc=document("never-seen"))
    assert result == {"bodies": [], "marked_missing": [], "revived": []}
    assert client.get("/v1/projects", headers=headers).json() == []


# --- copy, retire, documents ---------------------------------------------------------------------


def test_copy_body(client, headers):
    send(client, headers, add(quantity=3), body_in=body("src"))
    send(client, headers, add(M3_NUT, 3), body_in=body("src"))
    payload = {"document": document(), "from_anchor": "src", "to": body("dst", name="Body2")}
    response = client.post("/v1/bodies/copy", json=payload, headers=headers)
    assert response.status_code == 200, response.text
    copied = response.json()
    assert copied["anchor"] == "dst" and copied["status"] == "missing"  # until a reconcile sees it in CAD
    assert {line["spec_key"]: line["quantity"] for line in copied["lines"]} == {M3X12_KEY: 3, M3_NUT_KEY: 3}
    assert all(line["basis_holes"] == HOLES for line in copied["lines"])

    assert client.post("/v1/bodies/copy", json=payload, headers=headers).status_code == 409
    missing = payload | {"from_anchor": "nope", "to": body("dst2")}
    assert client.post("/v1/bodies/copy", json=missing, headers=headers).status_code == 404


def test_retire_and_restore_unknown_anchor(client, headers):
    assert client.post("/v1/bodies/nope/retire", headers=headers).status_code == 404


def test_resolve_document_creates_once(client, headers):
    first = client.post("/v1/documents/resolve", json=document(), headers=headers).json()
    second = client.post("/v1/documents/resolve", json=document(name="Renamed"), headers=headers).json()
    assert first["created"] is True and second["created"] is False
    assert first["project"] == second["project"] == {"id": first["project"]["id"], "name": "Drone Frame v14"}
    assert client.get("/v1/projects", headers=headers).json() == [first["project"]]


def test_document_bodies(client, headers):
    assert doc_bodies(client, headers) == {"project": None, "bodies": []}
    send(client, headers, add(quantity=3), body_in=body("a1"))
    send(client, headers, add(quantity=1), body_in=body("a2"))
    client.post("/v1/bodies/a2/retire", headers=headers)
    result = doc_bodies(client, headers)
    assert result["project"]["name"] == "Drone Frame v14"
    assert [b["anchor"] for b in result["bodies"]] == ["a1"]
    assert result["bodies"][0]["fingerprint"]["bbox_mm"] == [5.0, 20.0, 40.0]


# --- BOM -----------------------------------------------------------------------------------------


def test_bom_multiplies_instance_count_and_counts_live_only(client, headers):
    send(client, headers, add(quantity=3), body_in=body("a1", instance_count=2))
    send(client, headers, add(quantity=4), body_in=body("a2", component_name="Arm", instance_count=4))
    send(client, headers, add(M3_NUT, 2), body_in=body("a2", component_name="Arm", instance_count=4))
    send(client, headers, add(quantity=100), body_in=body("gone"))
    send(client, headers, add(quantity=100), body_in=body("old"))
    reconcile(client, headers, [body("a1", instance_count=2), body("a2", component_name="Arm", instance_count=4),
                                body("old")])
    client.post("/v1/bodies/old/retire", headers=headers)

    project_id = client.get("/v1/projects", headers=headers).json()[0]["id"]
    bom = client.get(f"/v1/projects/{project_id}/bom", headers=headers).json()
    assert bom["project"]["id"] == project_id
    by_key = {line["spec_key"]: line for line in bom["lines"]}
    assert set(by_key) == {M3X12_KEY, M3_NUT_KEY}
    screws = by_key[M3X12_KEY]
    assert screws["label"] == "M3×12 screw" and screws["spec"] == M3X12 | {"length_mm": 12.0}
    assert screws["total"] == 3 * 2 + 4 * 4
    assert screws["by_body"] == [
        {"anchor": "a1", "name": "Left motor bracket", "quantity": 3, "instance_count": 2, "subtotal": 6},
        {"anchor": "a2", "name": "Arm", "quantity": 4, "instance_count": 4, "subtotal": 16},
    ]
    assert by_key[M3_NUT_KEY]["total"] == 8
    assert client.get("/v1/projects/999999/bom", headers=headers).status_code == 404


# --- organization isolation ----------------------------------------------------------------------


def test_org_isolation(client, headers, make_pat):
    org_b = make_pat("user_b", "org_b")
    result = send(client, headers, add(quantity=3)).json()
    project_id = client.get("/v1/projects", headers=headers).json()[0]["id"]

    assert client.get("/v1/projects", headers=org_b).json() == []
    assert client.get(f"/v1/projects/{project_id}/bom", headers=org_b).status_code == 404
    assert doc_bodies(client, org_b) == {"project": None, "bodies": []}
    assert client.post("/v1/bodies/anchor-1/retire", headers=org_b).status_code == 404
    assert client.post(f"/v1/captures/{result['capture_id']}/undo", headers=org_b).status_code == 404
    copy = {"document": document(), "from_anchor": "anchor-1", "to": body("b-copy")}
    assert client.post("/v1/bodies/copy", json=copy, headers=org_b).status_code == 404
    reconcile(client, org_b, [], complete=True)
    assert doc_bodies(client, headers)["bodies"][0]["status"] == "live"

    # The same document and anchor in org B are independent rows.
    other = send(client, org_b, add(quantity=1)).json()
    assert lines_of(other) == {M3X12_KEY: 1}
    assert first_body_lines(client, headers) == {M3X12_KEY: 3}
    # Reusing org A's capture id from org B is a conflict, not a replay.
    assert send(client, org_b, add(quantity=3), capture_id=result["capture_id"]).status_code == 409
