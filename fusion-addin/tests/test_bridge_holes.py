import math

from ScrewceusBridge.bridge.holes import (
    CylinderFace,
    are_coaxial,
    group_holes,
    hole_diameters,
    holes_from_faces,
    is_concave,
    round_diameter,
)

Z = (0.0, 0.0, 1.0)


def cyl(diameter, center=(0.0, 0.0), axis=Z, concave=True, z=1.0, span=None, origin_z=0.0):
    """A cylinder around a z-parallel axis through ``center`` (or a custom axis through it)."""
    r = diameter / 2
    origin = (center[0], center[1], origin_z)
    point = (center[0] + r, center[1], z)
    normal = (-1.0, 0.0, 0.0) if concave else (1.0, 0.0, 0.0)
    return CylinderFace(origin=origin, axis=axis, radius=r, point=point, normal=normal, span_rad=span)


def test_simple_hole():
    assert holes_from_faces([cyl(3.4)]) == [{"diameter_mm": 3.4, "count": 1}]


def test_boss_is_not_a_hole():
    assert is_concave(cyl(6.0, concave=False)) is False
    assert holes_from_faces([cyl(6.0, concave=False)]) == []


def test_boss_around_a_hole_only_counts_the_hole():
    faces = [cyl(8.0, concave=False), cyl(3.4)]
    assert holes_from_faces(faces) == [{"diameter_mm": 3.4, "count": 1}]


def test_counterbore_is_one_hole_at_the_small_diameter():
    faces = [cyl(6.5, z=2.5, origin_z=3.0), cyl(3.4, z=0.5)]
    assert holes_from_faces(faces) == [{"diameter_mm": 3.4, "count": 1}]


def test_two_diameters():
    faces = [cyl(3.4, center=(x, 0.0)) for x in (0, 10, 20)] + [cyl(5.5, center=(x, 30.0)) for x in (0, 10)]
    assert holes_from_faces(faces) == [
        {"diameter_mm": 3.4, "count": 3},
        {"diameter_mm": 5.5, "count": 2},
    ]


def test_split_coaxial_faces_are_one_hole():
    r = 1.7
    half_a = CylinderFace(origin=(5, 5, 0), axis=Z, radius=r, point=(5 + r, 5, 1), normal=(-1, 0, 0),
                          span_rad=math.pi)
    half_b = CylinderFace(origin=(5, 5, 7), axis=(0, 0, -1), radius=r, point=(5 - r, 5, 1),
                          normal=(1, 0, 0), span_rad=math.pi)
    assert holes_from_faces([half_a, half_b]) == [{"diameter_mm": 3.4, "count": 1}]


def test_concave_fillet_and_slot_end_are_not_holes_when_span_is_known():
    assert holes_from_faces([cyl(4.0, span=math.pi / 2)]) == []
    assert holes_from_faces([cyl(4.0, span=math.pi)]) == []
    assert holes_from_faces([cyl(4.0, span=2 * math.pi)]) == [{"diameter_mm": 4.0, "count": 1}]


def test_unknown_span_follows_the_plain_contract_rule():
    assert holes_from_faces([cyl(4.0, span=None)]) == [{"diameter_mm": 4.0, "count": 1}]


def test_tilted_hole_concavity():
    axis = (1.0, 1.0, 0.0)
    # Radial direction perpendicular to the axis: (1, -1, 0)/sqrt2.
    s = 1 / math.sqrt(2)
    inside = CylinderFace(origin=(0, 0, 0), axis=axis, radius=2.0, point=(3 + 2 * s, 3 - 2 * s, 0),
                          normal=(-s, s, 0))
    outside = CylinderFace(origin=(0, 0, 0), axis=axis, radius=2.0, point=(3 + 2 * s, 3 - 2 * s, 0),
                           normal=(s, -s, 0))
    assert is_concave(inside) and not is_concave(outside)


def test_degenerate_inputs_are_not_holes():
    on_axis = CylinderFace(origin=(0, 0, 0), axis=Z, radius=1.0, point=(0, 0, 3), normal=(-1, 0, 0))
    zero_axis = CylinderFace(origin=(0, 0, 0), axis=(0, 0, 0), radius=1.0, point=(1, 0, 0), normal=(-1, 0, 0))
    zero_radius = CylinderFace(origin=(0, 0, 0), axis=Z, radius=0.0, point=(1, 0, 0), normal=(-1, 0, 0))
    assert hole_diameters([on_axis, zero_axis, zero_radius]) == []


def test_coaxial_requires_same_line():
    assert are_coaxial(cyl(3.4), cyl(6.0, origin_z=-4.0))
    assert not are_coaxial(cyl(3.4), cyl(3.4, center=(0.02, 0.0)))  # parallel, offset 0.02 mm
    assert not are_coaxial(cyl(3.4), cyl(3.4, axis=(0.0, 0.1, 1.0)))  # not parallel


def test_rounding_to_005():
    assert round_diameter(3.42) == 3.4
    assert round_diameter(3.43) == 3.45
    assert round_diameter(3.399999) == 3.4
    assert round_diameter(5.5000001) == 5.5


def test_grouping_merges_within_rounding_and_sorts():
    assert group_holes([5.51, 3.41, 3.39, 5.49]) == [
        {"diameter_mm": 3.4, "count": 2},
        {"diameter_mm": 5.5, "count": 2},
    ]


def test_grouping_drops_out_of_range_diameters():
    assert group_holes([0.01, 1000.0, 2.0]) == [{"diameter_mm": 2.0, "count": 1}]
