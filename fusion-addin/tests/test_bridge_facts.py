import json

import pytest
from ScrewceusBridge.bridge.facts import (
    RawCylinder,
    body_facts,
    build_fingerprint,
    document_info,
    scan_complete,
    timeline_at_end,
)


def _fingerprint():
    hole = RawCylinder(origin_cm=(1.0, 1.0, 0.0), axis=(0.0, 0.0, 1.0), radius_cm=0.17,
                       point_cm=(1.17, 1.0, 0.2), normal=(-1.0, 0.0, 0.0))
    boss = RawCylinder(origin_cm=(3.0, 1.0, 0.0), axis=(0.0, 0.0, 1.0), radius_cm=0.5,
                       point_cm=(3.5, 1.0, 0.2), normal=(1.0, 0.0, 0.0))
    return build_fingerprint(
        bbox_min_cm=(0.0, -1.0, 0.0),
        bbox_max_cm=(4.0, 1.0, 0.5),
        volume_cm3=3.5,
        area_cm2=22.0,
        face_count=18,
        cylinders=[hole, boss],
    )


def test_fingerprint_shape_and_units():
    fp = _fingerprint()
    assert list(fp) == ["bbox_mm", "volume_mm3", "area_mm2", "face_count", "holes"]
    assert fp["bbox_mm"] == [5.0, 20.0, 40.0]  # sorted, mm
    assert fp["volume_mm3"] == 3500.0
    assert fp["area_mm2"] == 2200.0
    assert fp["face_count"] == 18
    assert fp["holes"] == [{"diameter_mm": 3.4, "count": 1}]
    json.dumps(fp)  # plain JSON types only


def test_fingerprint_matches_the_shared_pydantic_model():
    fingerprint = pytest.importorskip("screwceus_fasteners.fingerprint")
    fp = _fingerprint()
    assert fingerprint.Fingerprint.model_validate(fp).model_dump(mode="json") == fp


def test_fingerprint_clamps_bad_numbers():
    fp = build_fingerprint(bbox_min_cm=(0, 0, 0), bbox_max_cm=(1, 1, 1), volume_cm3=float("nan"),
                           area_cm2=-2.0, face_count=-1)
    assert fp["volume_mm3"] == 0.0 and fp["area_mm2"] == 200.0 and fp["face_count"] == 0
    assert fp["holes"] == []


def test_cached_holes_are_used_verbatim():
    holes = [{"diameter_mm": 5.5, "count": 2}]
    fp = build_fingerprint(bbox_min_cm=(0, 0, 0), bbox_max_cm=(1, 2, 3), volume_cm3=1, area_cm2=1,
                           face_count=6, holes=holes)
    assert fp["holes"] == holes


def test_body_facts_shape():
    facts = body_facts(token="tok", anchor="", name="Body1", component_name="Bracket", component_id="cid",
                       instance_count=0, external=False, fingerprint=_fingerprint())
    assert list(facts) == ["token", "anchor", "name", "component_name", "component_id", "instance_count",
                           "external", "fingerprint"]
    assert facts["anchor"] is None
    assert facts["instance_count"] == 1


def test_document_info_and_complete_flag():
    saved = document_info(document_id="urn:adsk.wipprod:dm.lineage:abc", name="Drone Frame v14",
                          timeline_at_end=True)
    assert saved == {"cad_system": "fusion", "document_id": "urn:adsk.wipprod:dm.lineage:abc",
                     "name": "Drone Frame v14", "timeline_at_end": True}
    unsaved = document_info(document_id=None, name="Untitled", timeline_at_end=True)
    rolled_back = document_info(document_id="urn:x", name="A", timeline_at_end=False)
    assert scan_complete(saved, had_errors=False) is True
    assert scan_complete(saved, had_errors=True) is False
    assert scan_complete(unsaved, had_errors=False) is False
    assert scan_complete(rolled_back, had_errors=False) is False
    assert scan_complete(None, had_errors=False) is False


def test_timeline_at_end():
    assert timeline_at_end(is_direct=True, marker_position=None, count=None) is True
    assert timeline_at_end(is_direct=False, marker_position=7, count=7) is True
    assert timeline_at_end(is_direct=False, marker_position=3, count=7) is False
    assert timeline_at_end(is_direct=False, marker_position=None, count=7) is False
