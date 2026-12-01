"""Selection / scan / tag logic against a fake ``adsk`` (see fake_adsk.py)."""

import math

import fake_adsk as fa
import pytest

fa.install()  # must run before fusion_facts imports adsk

from ScrewceusBridge.bridge import fusion_facts as ff
from ScrewceusBridge.bridge.errors import BridgeError

A1 = "6f1c1e3e-2a8b-4d0e-9a51-5b0f3f7d2c11"


@pytest.fixture
def world():
    ff._hole_cache.clear()
    app = fa.Application()
    fa.Application._instance = app

    root = fa.Component("Drone Frame", "root-id")
    fillet = fa.BRepFace(fa.Cylinder((0, 0, 0), (0, 0, 1), 0.2), point=(0.2, 0, 0.1), normal=(-1, 0, 0),
                         edges=[fa.BRepEdge(fa.Arc3D(0.2, 0.0, math.pi / 2))])
    boss = fa.BRepFace(fa.Cylinder((5, 5, 0), (0, 0, 1), 0.4), point=(5.4, 5, 0.1), normal=(1, 0, 0),
                       edges=[fa.BRepEdge(fa.Circle3D(0.4))])
    plate = fa.BRepBody("Plate", root, faces=[fa.hole_face((1, 1), 0.34), fa.hole_face((2, 1), 0.34), fillet, boss,
                                              fa.BRepFace(fa.Plane())], size=(4.0, 2.0, 0.5))
    sheet = fa.BRepBody("Sketch surface", root, solid=False)
    root.bRepBodies.extend([plate, sheet])

    bracket_comp = fa.Component("Left motor bracket", "bracket-id")
    bracket = fa.BRepBody("Bracket", bracket_comp, faces=[fa.hole_face((0, 0), 0.55)])
    bracket_comp.bRepBodies.append(bracket)

    vendor = fa.Component("Vendor part", "vendor-id")
    vendor_body = fa.BRepBody("Vendor body", vendor)
    vendor.bRepBodies.append(vendor_body)
    screw = fa.Component("Vendor screw", "screw-id")
    screw_body = fa.BRepBody("Screw", screw)
    screw.bRepBodies.append(screw_body)
    vendor.occurrences.append(fa.Occurrence(screw))

    bracket_occ_1 = fa.Occurrence(bracket_comp)
    vendor_occ = fa.Occurrence(vendor, referenced=True)
    root.occurrences.extend([bracket_occ_1, fa.Occurrence(bracket_comp), vendor_occ])

    doc = fa.Document("Drone Frame v14", "urn:adsk.wipprod:dm.lineage:abc")
    design = fa.Design(doc, root, [bracket_comp, vendor, screw])
    app.activeProduct = design
    app.activeDocument = doc
    return {
        "app": app, "design": design, "doc": doc, "plate": plate, "bracket": bracket, "vendor_body": vendor_body,
        "screw_body": screw_body, "vendor_occ": vendor_occ, "bracket_occ": bracket_occ_1, "root": root,
    }


def _by_name(bodies):
    return {b["name"]: b for b in bodies}


def test_scan_lists_every_solid_body_once(world):
    result = ff.op_scan({})
    assert result["document"] == {"cad_system": "fusion", "document_id": "urn:adsk.wipprod:dm.lineage:abc",
                                  "name": "Drone Frame v14", "timeline_at_end": True}
    assert result["complete"] is True
    bodies = _by_name(result["bodies"])
    assert sorted(bodies) == ["Bracket", "Plate", "Screw", "Vendor body"]

    plate = bodies["Plate"]
    assert plate["component_name"] == "Drone Frame" and plate["component_id"] == "root-id"
    assert plate["instance_count"] == 1 and plate["external"] is False and plate["anchor"] is None
    assert plate["fingerprint"] == {"bbox_mm": [5.0, 20.0, 40.0], "volume_mm3": 4000.0, "area_mm2": 2200.0,
                                    "face_count": 5, "holes": [{"diameter_mm": 3.4, "count": 2}]}
    assert bodies["Bracket"]["instance_count"] == 2
    assert bodies["Bracket"]["fingerprint"]["holes"] == [{"diameter_mm": 5.5, "count": 1}]
    assert bodies["Vendor body"]["external"] is True
    assert bodies["Screw"]["external"] is True  # nested inside an xref


def test_scan_incomplete_when_unsaved_or_rolled_back(world):
    world["doc"].dataFile = None
    assert ff.op_scan({})["complete"] is False
    world["doc"].dataFile = fa.types.SimpleNamespace(id="urn:x")
    world["design"].timeline.markerPosition = 2
    result = ff.op_scan({})
    assert result["document"]["timeline_at_end"] is False and result["complete"] is False


def test_direct_design_counts_as_timeline_at_end(world):
    world["design"].designType = fa.DesignTypes.DirectDesignType
    world["design"].timeline.markerPosition = 0
    assert ff.op_scan({})["complete"] is True


def test_no_design(world):
    world["app"].activeProduct = None
    world["app"].activeDocument = None
    assert ff.op_scan({}) == {"document": None, "bodies": [], "complete": False}
    assert ff.op_selection({}) == {"document": None, "selected": []}
    with pytest.raises(BridgeError) as info:
        ff.op_tag({"token": "x", "anchor": A1})
    assert (info.value.status, info.value.code) == (409, "no_design")


def test_selection_resolves_faces_edges_proxies_and_occurrences(world):
    plate, bracket = world["plate"], world["bracket"]
    sels = world["app"].userInterface.activeSelections
    edge = fa.BRepEdge(fa.Line3D(), body=plate)
    sels.extend(fa.Selection(e) for e in [plate.faces[0], edge, bracket.proxy(), world["vendor_occ"]])
    result = ff.op_selection({})
    names = [b["name"] for b in result["selected"]]
    assert names == ["Plate", "Bracket", "Vendor body", "Screw"]
    selected = _by_name(result["selected"])
    assert selected["Bracket"]["token"] == bracket.entityToken  # the native body, not the proxy
    assert selected["Bracket"]["instance_count"] == 2
    assert selected["Vendor body"]["external"] is True


def test_selection_is_capped_at_16(world):
    root = world["root"]
    extra = [fa.BRepBody(f"B{i}", root) for i in range(20)]
    root.bRepBodies.extend(extra)
    world["app"].userInterface.activeSelections.extend(fa.Selection(b) for b in extra)
    assert len(ff.op_selection({})["selected"]) == 16


def test_selection_flags_an_anchor_carried_by_two_bodies(world):
    plate, bracket = world["plate"], world["bracket"]
    plate.attributes.add("screwceus", "anchor", A1)
    sels = world["app"].userInterface.activeSelections
    sels.append(fa.Selection(plate))
    assert ff.op_selection({})["selected"][0]["anchor_shared"] is False
    bracket.attributes.add("screwceus", "anchor", A1)  # a pasted copy carries its source's attribute
    assert ff.op_selection({})["selected"][0]["anchor_shared"] is True


def test_tag_adds_moves_and_refuses(world):
    plate, bracket = world["plate"], world["bracket"]
    first = ff.op_tag({"token": plate.entityToken, "anchor": A1})
    assert first["ok"] is True and first["body"]["anchor"] == A1 and first["body"]["name"] == "Plate"

    moved = ff.op_tag({"token": bracket.entityToken, "anchor": A1})
    assert moved["body"]["anchor"] == A1
    assert plate.attributes.itemByName("screwceus", "anchor") is None
    assert len(world["design"].findAttributes("screwceus", "anchor")) == 1

    again = ff.op_tag({"token": bracket.entityToken, "anchor": A1})  # idempotent
    assert again["body"]["anchor"] == A1 and len(bracket.attributes) == 1

    with pytest.raises(BridgeError) as info:
        ff.op_tag({"token": world["vendor_body"].entityToken, "anchor": A1})
    assert (info.value.status, info.value.code) == (409, "external")

    with pytest.raises(BridgeError) as info:
        ff.op_tag({"token": "stale", "anchor": A1})
    assert (info.value.status, info.value.code) == (404, "not_found")


def test_hole_cache_reuses_results(world):
    ff.op_scan({})
    assert ff._hole_cache
    world["plate"].faces[0].geometry = None  # would break extraction if it ran again
    plate = _by_name(ff.op_scan({})["bodies"])["Plate"]
    assert plate["fingerprint"]["holes"] == [{"diameter_mm": 3.4, "count": 2}]


def test_ops_table_matches_server_routes():
    assert set(ff.OPS) == {"selection", "scan", "tag"}


def test_addin_module_imports():
    from ScrewceusBridge.bridge import addin

    assert callable(addin.start) and callable(addin.stop)
