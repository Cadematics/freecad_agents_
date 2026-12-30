"""Agent 3: Mesh & Prep Agent."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from langchain_core.messages import AIMessage

from backend.core.schemas import ArtifactRef, MeshSpec
from backend.graph.state import CADOrchestratorState
from backend.memory.store import ProjectMemoryStore


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def make_mesh_prep_node(
    memory_store: ProjectMemoryStore,
) -> Callable[[CADOrchestratorState], dict[str, Any]]:
    """Create the Mesh & Prep LangGraph node."""

    def mesh_prep_node(state: CADOrchestratorState) -> dict[str, Any]:
        mesh_spec = state.mesh_spec or MeshSpec()
        manifest = state.latest_manifest
        if manifest is None or manifest.status != "ok":
            return {
                "validation_errors": ["Mesh & Prep requires a successful CAD build manifest first."],
                "messages": [AIMessage(content="Mesh & Prep: Cannot mesh without a valid CAD build.")],
            }

        run_dir = Path(manifest.run_dir)
        artifacts_dir = run_dir / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        stl_path_str = manifest.exported.get("stl")
        watertight = False
        vertex_count = 0
        face_count = 0
        volume = float(manifest.metrics.get("volume_mm3", 0.0))

        if stl_path_str and Path(stl_path_str).exists():
            try:
                import trimesh

                mesh = trimesh.load(stl_path_str)
                watertight = bool(getattr(mesh, "is_watertight", False))
                vertex_count = int(len(getattr(mesh, "vertices", [])))
                face_count = int(len(getattr(mesh, "faces", [])))
                if getattr(mesh, "volume", None):
                    volume = float(abs(mesh.volume))
            except Exception:
                watertight = manifest.bbox is not None
        else:
            watertight = manifest.bbox is not None

        mesh_report = {
            "run_id": manifest.run_id,
            "algorithm": mesh_spec.algorithm,
            "mesh_size_mm": mesh_spec.mesh_size_mm,
            "element_order": mesh_spec.element_order,
            "patch_groups": mesh_spec.patch_groups,
            "watertight": watertight,
            "surface_vertices": vertex_count,
            "surface_faces": face_count,
            "volume_mm3": volume,
        }
        report_path = (artifacts_dir / "mesh_prep.json").resolve()
        report_path.write_text(json.dumps(mesh_report, indent=2), encoding="utf-8")

        mesh_ref = ArtifactRef(
            kind="mesh_report",
            path=str(report_path),
            run_id=manifest.run_id,
            sha256=_sha256_file(report_path),
            size_bytes=report_path.stat().st_size,
        )
        if state.thread_id:
            memory_store.register_artifacts(state.thread_id, [mesh_ref])

        updated_exported = dict(manifest.exported)
        updated_exported["mesh_report"] = str(report_path)
        updated_metrics = dict(manifest.metrics)
        updated_metrics["mesh_watertight"] = watertight
        updated_metrics["mesh_faces"] = face_count
        updated_manifest = manifest.model_copy(
            update={"exported": updated_exported, "metrics": updated_metrics}
        )

        artifacts = list(state.artifacts) + [mesh_ref]
        return {
            "mesh_spec": mesh_spec,
            "latest_manifest": updated_manifest,
            "artifacts": artifacts,
            "messages": [
                AIMessage(
                    content=(
                        f"Mesh & Prep: Prepared {mesh_spec.algorithm} mesh config "
                        f"({mesh_spec.mesh_size_mm} mm, watertight={watertight}, faces={face_count})."
                    )
                )
            ],
        }

    return mesh_prep_node
