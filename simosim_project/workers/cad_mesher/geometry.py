import json
from pathlib import Path
import cadquery as cq


def generate_heatsink_step(
    output_dir: Path,
    base_x: float = 10.0,
    base_y: float = 10.0,
    base_thickness: float = 2.0,
    fin_count: int = 5,
    fin_height: float = 8.0,
    fin_thickness: float = 0.8,
) -> dict:
    """
    Generate a parametric heat sink STEP file and a deterministic faces.json manifest.
    All dimensions in mm.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    step_path = output_dir / "model.step"
    faces_path = output_dir / "faces.json"

    # Basic geometry validation
    total_fin_width = fin_count * fin_thickness
    if total_fin_width >= base_x:
        raise ValueError(
            f"Fins too wide ({total_fin_width} mm) for base width ({base_x} mm)."
        )

    # Base plate
    result = cq.Workplane("XY").box(base_x, base_y, base_thickness, centered=(True, True, False))

    # Evenly spaced fins along X axis
    gap = (base_x - total_fin_width) / (fin_count - 1) if fin_count > 1 else 0.0
    start_x = -base_x / 2.0 + fin_thickness / 2.0

    for i in range(fin_count):
        cx = start_x + i * (fin_thickness + gap) if fin_count > 1 else 0.0
        fin = (
            cq.Workplane("XY")
            .workplane(offset=base_thickness)
            .center(cx, 0.0)
            .box(fin_thickness, base_y, fin_height, centered=(True, True, False))
        )
        result = result.union(fin)

    # Export STEP
    cq.exporters.export(result, str(step_path))

    # Extract deterministic face manifest
    solid = result.val()
    faces_manifest = []
    for idx, face in enumerate(solid.Faces(), start=1):
        center = face.Center()
        bb = face.BoundingBox()
        faces_manifest.append(
            {
                "face_id": idx,
                "area_mm2": round(face.Area(), 4),
                "center": [round(center.x, 4), round(center.y, 4), round(center.z, 4)],
                "bbox": {
                    "min": [round(bb.xmin, 4), round(bb.ymin, 4), round(bb.zmin, 4)],
                    "max": [round(bb.xmax, 4), round(bb.ymax, 4), round(bb.zmax, 4)],
                },
            }
        )

    manifest = {
        "units": "mm",
        "face_count": len(faces_manifest),
        "faces": faces_manifest,
    }
    faces_path.write_text(json.dumps(manifest, indent=2))

    return {
        "step_path": str(step_path),
        "faces_path": str(faces_path),
        "face_count": len(faces_manifest),
    }
