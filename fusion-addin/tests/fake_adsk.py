"""A tiny stand-in for Fusion's ``adsk`` package, just enough to drive ``fusion_facts``.

It models the API members the add-in uses (as verified against Autodesk's reference) so the
selection/scan/tag logic can be tested outside Fusion. It is not a geometry kernel.
"""

from __future__ import annotations

import itertools
import math
import sys
import types


class Coll(list):
    @property
    def count(self):
        return len(self)

    def item(self, i):
        return self[i]


class _Castable:
    @classmethod
    def cast(cls, obj):
        return obj if isinstance(obj, cls) else None

    @classmethod
    def classType(cls):
        return f"adsk::core::{cls.__name__}"

    @property
    def objectType(self):
        return self.classType()


# adsk.core ------------------------------------------------------------------------------------


class Point3D:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class Vector3D(Point3D):
    pass


class Surface(_Castable):
    surfaceType = 0


class Cylinder(Surface):
    surfaceType = 1

    def __init__(self, origin, axis, radius):
        self.origin, self.axis, self.radius = Point3D(*origin), Vector3D(*axis), radius


class Plane(Surface):
    surfaceType = 2


class SurfaceTypes:
    CylinderSurfaceType = 1
    PlaneSurfaceType = 2


class Circle3D(_Castable):
    def __init__(self, radius):
        self.radius = radius


class Arc3D(_Castable):
    def __init__(self, radius, start, end):
        self.radius, self.startAngle, self.endAngle = radius, start, end


class Line3D(_Castable):
    pass


class Selection:
    def __init__(self, entity):
        self.entity = entity


class UserInterface:
    def __init__(self):
        self.activeSelections = Coll()


class Document:
    def __init__(self, name, data_file_id=None):
        self.name = name
        self.dataFile = types.SimpleNamespace(id=data_file_id) if data_file_id else None


class Application:
    _instance = None

    def __init__(self):
        self.userInterface = UserInterface()
        self.activeProduct = None
        self.activeDocument = None

    @classmethod
    def get(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance


class _Handler:
    def __init__(self):
        pass


class CustomEventHandler(_Handler):
    pass


class DocumentEventHandler(_Handler):
    pass


class CustomEventArgs(_Castable):
    pass


# adsk.fusion ----------------------------------------------------------------------------------

_tokens = itertools.count(1)


class Attribute:
    def __init__(self, owner, group, name, value):
        self.parent, self.groupName, self.name, self.value = owner, group, name, value

    def deleteMe(self):
        self.parent.attributes.remove(self)
        return True


class Attributes(list):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def itemByName(self, group, name):
        return next((a for a in self if a.groupName == group and a.name == name), None)

    def add(self, group, name, value):
        existing = self.itemByName(group, name)
        if existing is not None:
            existing.value = value
            return existing
        attr = Attribute(self.owner, group, name, value)
        self.append(attr)
        return attr


class Evaluator:
    def __init__(self, normal):
        self.normal = normal

    def getNormalAtPoint(self, _point):
        return True, Vector3D(*self.normal)


class BRepEdge(_Castable):
    def __init__(self, geometry, body=None):
        self.geometry, self.body = geometry, body


class BRepVertex(_Castable):
    def __init__(self, body):
        self.body = body


class BRepFace(_Castable):
    def __init__(self, geometry, point=(0, 0, 0), normal=(0, 0, 1), edges=()):
        self.geometry = geometry
        self.pointOnFace = Point3D(*point)
        self.evaluator = Evaluator(normal)
        self.edges = Coll(edges)
        self.body = None


def hole_face(center, diameter_cm, full=True):
    r = diameter_cm / 2
    edge = Circle3D(r) if full else Arc3D(r, 0.0, math.pi / 2)
    return BRepFace(Cylinder((center[0], center[1], 0), (0, 0, 1), r), point=(center[0] + r, center[1], 0.1),
                    normal=(-1, 0, 0), edges=[BRepEdge(edge)])


class BoundingBox3D:
    def __init__(self, lo, hi):
        self.minPoint, self.maxPoint = Point3D(*lo), Point3D(*hi)


class BRepBody(_Castable):
    def __init__(self, name, component, faces=(), size=(1.0, 2.0, 3.0), solid=True):
        self.name = name
        self.parentComponent = component
        self.isSolid = solid
        self.faces = Coll(faces)
        for face in self.faces:
            face.body = self
        self.boundingBox = BoundingBox3D((0, 0, 0), size)
        self.volume = size[0] * size[1] * size[2]
        self.area = 2 * (size[0] * size[1] + size[1] * size[2] + size[0] * size[2])
        self.attributes = Attributes(self)
        self.nativeObject = None
        self.entityToken = f"tok-{next(_tokens)}"

    def proxy(self):
        p = BRepBody.__new__(BRepBody)
        p.__dict__.update(self.__dict__)
        p.nativeObject = self
        p.entityToken = f"tok-{next(_tokens)}"
        return p

    def __eq__(self, other):
        a = self.nativeObject or self
        b = (other.nativeObject or other) if isinstance(other, BRepBody) else other
        return a is b

    __hash__ = object.__hash__


class Component(_Castable):
    def __init__(self, name, cid):
        self.name, self.id = name, cid
        self.bRepBodies = Coll()
        self.occurrences = Coll()  # direct children
        self._root = None

    @property
    def allOccurrences(self):
        out = Coll()
        for occ in self.occurrences:
            out.append(occ)
            for child in occ.component.allOccurrences:
                out.append(Occurrence(child.component, child.isReferencedComponent, parent=occ))
        return out

    def allOccurrencesByComponent(self, comp):
        return Coll(o for o in self.allOccurrences if o.component is comp)


class Occurrence(_Castable):
    def __init__(self, component, referenced=False, parent=None):
        self.component, self.isReferencedComponent, self.assemblyContext = component, referenced, parent


class DesignTypes:
    DirectDesignType = 0
    ParametricDesignType = 1


class Design(_Castable):
    def __init__(self, document, root, components, marker=5, count=5, direct=False):
        self.parentDocument = document
        self.rootComponent = root
        self.allComponents = Coll([root, *components])
        self.designType = DesignTypes.DirectDesignType if direct else DesignTypes.ParametricDesignType
        self.timeline = types.SimpleNamespace(markerPosition=marker, count=count)

    def _bodies(self):
        for comp in self.allComponents:
            yield from comp.bRepBodies

    def findEntityByToken(self, token):
        return [b for b in self._bodies() if b.entityToken == token]

    def findAttributes(self, group, name):
        return [a for b in self._bodies() for a in b.attributes if a.groupName == group and a.name == name]


def install() -> types.ModuleType:
    """Register fake ``adsk``, ``adsk.core`` and ``adsk.fusion`` modules in ``sys.modules``."""
    core = types.ModuleType("adsk.core")
    fusion = types.ModuleType("adsk.fusion")
    for name in ("Point3D", "Vector3D", "Surface", "Cylinder", "SurfaceTypes", "Circle3D", "Arc3D", "Line3D",
                 "Application", "CustomEventHandler", "DocumentEventHandler", "CustomEventArgs"):
        setattr(core, name, globals()[name])
    for name in ("BRepBody", "BRepFace", "BRepEdge", "BRepVertex", "Component", "Occurrence", "Design",
                 "DesignTypes"):
        setattr(fusion, name, globals()[name])
    adsk = types.ModuleType("adsk")
    adsk.core, adsk.fusion = core, fusion
    sys.modules.update({"adsk": adsk, "adsk.core": core, "adsk.fusion": fusion})
    return adsk
