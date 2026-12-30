"""Example parametric FreeCAD bracket script: 80 x 40 x 6 mm with a 5 mm radius through-hole."""

from __future__ import annotations

from typing import Any


def build(doc: Any, spec: dict[str, Any]) -> Any:
    """Build a parametric rectangular bracket with a centered through-hole."""
    import FreeCAD
    import Part

    params = spec.get("params", {}) if isinstance(spec, dict) else {}
    length = float(params.get("length", 80.0))
    width = float(params.get("width", 40.0))
    thickness = float(params.get("thickness", 6.0))
    hole_radius = float(params.get("hole_radius", 5.0))

    plate = Part.makeBox(length, width, thickness)
    hole = Part.makeCylinder(
        hole_radius,
        thickness + 2.0,
        FreeCAD.Vector(length / 2.0, width / 2.0, -1.0),
        FreeCAD.Vector(0.0, 0.0, 1.0),
    )
    bracket_shape = plate.cut(hole)

    obj = doc.addObject("Part::Feature", "Bracket")
    obj.Shape = bracket_shape
    doc.recompute()
    return obj
