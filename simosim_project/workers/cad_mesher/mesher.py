import json
from pathlib import Path
import gmsh


def mesh_step_file(
    step_path: Path,
    output_dir: Path,
    min_size: float = 0.5,
    max_size: float = 2.0,
) -> dict:
    """
    Mesh a STEP file into a 3D tetrahedral .msh file using Gmsh and run quality gates.
    """
    mesh_path = output_dir / "mesh.msh"
    report_path = output_dir / "mesh_report.json"

    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        gmsh.model.add("simosim_part")
        gmsh.model.occ.importShapes(str(step_path))
        gmsh.model.occ.synchronize()

        gmsh.option.setNumber("Mesh.CharacteristicLengthMin", min_size)
        gmsh.option.setNumber("Mesh.CharacteristicLengthMax", max_size)
        gmsh.model.mesh.generate(3)

        # Collect 3D tetrahedral elements (type 4 = 4-node tetrahedron)
        tet_tags, _ = gmsh.model.mesh.getElementsByType(4)
        node_tags, _, _ = gmsh.model.mesh.getNodes()

        # Quality metric: SICN (signed inverse condition number; >0 means valid element)
        qualities = gmsh.model.mesh.getElementQualities(tet_tags, "minSICN")
        min_q = float(min(qualities)) if len(qualities) else 0.0
        max_q = float(max(qualities)) if len(qualities) else 0.0
        negative_elements = sum(1 for q in qualities if q <= 0.0)

        gmsh.write(str(mesh_path))

        report = {
            "passed_quality_gate": len(tet_tags) > 0 and negative_elements == 0,
            "node_count": len(node_tags),
            "tet_element_count": len(tet_tags),
            "negative_jacobian_count": negative_elements,
            "min_sicn_quality": round(min_q, 4),
            "max_sicn_quality": round(max_q, 4),
            "min_size_mm": min_size,
            "max_size_mm": max_size,
        }
        report_path.write_text(json.dumps(report, indent=2))
        return {"mesh_path": str(mesh_path), "report": report}
    finally:
        gmsh.finalize()
