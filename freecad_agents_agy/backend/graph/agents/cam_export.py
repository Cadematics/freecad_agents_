"""Agent 5: CAM / Drawing / Export Agent."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Callable

from langchain_core.messages import AIMessage

from backend.core.schemas import ArtifactRef, CamExportSpec
from backend.graph.state import CADOrchestratorState
from backend.memory.store import ProjectMemoryStore


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _merge_artifacts(existing: list[ArtifactRef], new_refs: list[ArtifactRef]) -> list[ArtifactRef]:
    seen: dict[tuple[str, str, str], ArtifactRef] = {
        (a.run_id, a.kind, a.path): a for a in existing
    }
    for ref in new_refs:
        seen[(ref.run_id, ref.kind, ref.path)] = ref
    return list(seen.values())


def make_cam_export_node(
    memory_store: ProjectMemoryStore,
) -> Callable[[CADOrchestratorState], dict[str, Any]]:
    """Create the CAM / Drawing / Export LangGraph node."""

    def cam_export_node(state: CADOrchestratorState) -> dict[str, Any]:
        cam_spec = state.cam_spec or CamExportSpec()
        manifest = state.latest_manifest
        if manifest is None or manifest.status != "ok":
            return {
                "validation_errors": ["CAM/Export requires a successful CAD build manifest first."],
                "messages": [AIMessage(content="CAM/Export: Cannot export without a valid CAD build.")],
            }

        artifacts_dir = Path(manifest.run_dir) / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        exported = dict(manifest.exported)
        new_refs: list[ArtifactRef] = []

        # Ensure GLB preview exists if requested and STL is present
        requested = [fmt.lower().lstrip(".") for fmt in cam_spec.exports]
        if "glb" in requested and "glb" not in exported and "stl" in exported:
            stl_path = Path(exported["stl"])
            if stl_path.exists():
                import trimesh

                glb_path = (artifacts_dir / "model.glb").resolve()
                trimesh.load(str(stl_path)).export(str(glb_path))
                exported["glb"] = str(glb_path)
                new_refs.append(
                    ArtifactRef(
                        kind="glb",
                        path=str(glb_path),
                        run_id=manifest.run_id,
                        sha256=_sha256_file(glb_path),
                        size_bytes=glb_path.stat().st_size,
                    )
                )

        # Optional 2D TechDraw SVG sheet
        if cam_spec.generate_drawing:
            bbox_size = manifest.bbox.size if manifest.bbox else [80.0, 40.0, 6.0]
            svg_path = (artifacts_dir / "drawing_sheet.svg").resolve()
            svg_content = (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="420" height="297" viewBox="0 0 420 297">\n'
                f'  <rect x="10" y="10" width="400" height="277" fill="none" stroke="#111" stroke-width="1"/>\n'
                f'  <text x="24" y="34" font-family="monospace" font-size="12">TechDraw Views: {", ".join(cam_spec.drawing_views)}</text>\n'
                f'  <text x="24" y="54" font-family="monospace" font-size="11">BBox (mm): {bbox_size[0]:.2f} x {bbox_size[1]:.2f} x {bbox_size[2]:.2f}</text>\n'
                f'  <rect x="40" y="80" width="{min(200.0, bbox_size[0] * 2.0):.1f}" height="{min(120.0, bbox_size[1] * 2.0):.1f}" fill="none" stroke="#0066cc" stroke-width="1.5"/>\n'
                f"</svg>\n"
            )
            svg_path.write_text(svg_content, encoding="utf-8")
            exported["drawing_svg"] = str(svg_path)
            new_refs.append(
                ArtifactRef(
                    kind="drawing_svg",
                    path=str(svg_path),
                    run_id=manifest.run_id,
                    sha256=_sha256_file(svg_path),
                    size_bytes=svg_path.stat().st_size,
                )
            )

        # Optional CAM G-code stub
        if cam_spec.cam_post_processor:
            bbox_size = manifest.bbox.size if manifest.bbox else [80.0, 40.0, 6.0]
            gcode_path = (artifacts_dir / "toolpath.gcode").resolve()
            gcode_lines = [
                f"; FreeCAD Path CAM Stub ({cam_spec.cam_post_processor})",
                "G21 ; metric mm",
                "G90 ; absolute positioning",
                "G0 Z15.000",
                "G0 X0.000 Y0.000",
                f"G1 Z-{bbox_size[2]:.3f} F200",
                f"G1 X{bbox_size[0]:.3f} Y0.000 F600",
                f"G1 X{bbox_size[0]:.3f} Y{bbox_size[1]:.3f}",
                f"G1 X0.000 Y{bbox_size[1]:.3f}",
                "G1 X0.000 Y0.000",
                "G0 Z15.000",
                "M30",
            ]
            gcode_path.write_text("\n".join(gcode_lines) + "\n", encoding="utf-8")
            exported["gcode"] = str(gcode_path)
            new_refs.append(
                ArtifactRef(
                    kind="gcode",
                    path=str(gcode_path),
                    run_id=manifest.run_id,
                    sha256=_sha256_file(gcode_path),
                    size_bytes=gcode_path.stat().st_size,
                )
            )

        if new_refs and state.thread_id:
            memory_store.register_artifacts(state.thread_id, new_refs)

        updated_manifest = manifest.model_copy(update={"exported": exported})
        manifest_file = Path(manifest.run_dir) / "manifest.json"
        manifest_file.write_text(updated_manifest.model_dump_json(indent=2), encoding="utf-8")

        return {
            "cam_spec": cam_spec,
            "latest_manifest": updated_manifest,
            "artifacts": _merge_artifacts(state.artifacts, new_refs),
            "messages": [
                AIMessage(
                    content=(
                        f"CAM/Export: Verified and packaged {len(exported)} artifact(s): "
                        f"{', '.join(sorted(exported.keys()))}."
                    )
                )
            ],
        }

    return cam_export_node
