import os
import json
import Part
import FreeCAD as App

def build(doc, spec):
    p = spec.get("params", {})
    length = float(p.get("length", 80.0))
    width = float(p.get("width", 40.0))
    thickness = float(p.get("thickness", 6.0))
    hole_r = float(p.get("hole_radius", 5.0))

    plate = Part.makeBox(length, width, thickness)
    hole_pos = App.Vector(length * 0.75, width * 0.5, -1.0)
    hole = Part.makeCylinder(hole_r, thickness + 2.0, hole_pos)
    solid = plate.cut(hole)

    obj = doc.addObject("Part::Feature", "Bracket")
    obj.Shape = solid
    doc.recompute()
    return [obj]
