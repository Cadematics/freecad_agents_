"""Agent 4: Simulation (FEM / CalculiX) Agent with HITL approval hook."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from langchain_core.messages import AIMessage
from langgraph.types import interrupt

from backend.core.schemas import ArtifactRef, SimSpec
from backend.graph.state import CADOrchestratorState
from backend.memory.store import ProjectMemoryStore


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def make_simulation_node(
    memory_store: ProjectMemoryStore,
) -> Callable[[CADOrchestratorState], dict[str, Any]]:
    """Create the Simulation LangGraph node with optional HITL approval gate."""

    def simulation_node(state: CADOrchestratorState) -> dict[str, Any]:
        sim_spec = state.sim_spec or SimSpec()
        manifest = state.latest_manifest
        if manifest is None or manifest.status != "ok":
            return {
                "validation_errors": ["Simulation requires a successful CAD build manifest first."],
                "messages": [AIMessage(content="Simulation: Cannot configure FEM without valid CAD geometry.")],
            }

        # Expensive solve gate: require human approval for fine meshes or modal/thermal analyses
        needs_approval = state.approval_required or (
            sim_spec.mesh.mesh_size_mm <= 2.0 or sim_spec.analysis_type in ("modal", "thermal")
        )
        if needs_approval:
            reason = (
                state.approval_reason
                or f"FEM {sim_spec.analysis_type} solve (mesh={sim_spec.mesh.mesh_size_mm} mm) requires approval."
            )
            decision = interrupt(
                {
                    "type": "approval_required",
                    "agent": "simulation",
                    "reason": reason,
                    "sim_spec": sim_spec.model_dump(mode="json"),
                }
            )
            approved = bool(decision.get("approved", True)) if isinstance(decision, dict) else bool(decision)
            if not approved:
                updated_plan = [
                    t.model_copy(update={"status": "skipped"})
                    if t.agent == "simulation" and t.status == "in_progress"
                    else t
                    for t in state.plan
                ]
                return {
                    "plan": updated_plan,
                    "approval_required": False,
                    "approval_reason": "",
                    "messages": [AIMessage(content="Simulation: Skipped per human approval decision.")],
                }

        run_dir = Path(manifest.run_dir)
        artifacts_dir = run_dir / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        # Analytical sanity estimate + FreeCAD FEM CalculiX deck metadata
        material = sim_spec.material
        youngs_mpa = float(material.get("youngs_modulus_mpa", 210000.0))
        load_n = float(sim_spec.loads[0].get("magnitude_n", 500.0)) if sim_spec.loads else 500.0
        bbox_size = manifest.bbox.size if manifest.bbox else [80.0, 40.0, 6.0]
        section_area_mm2 = max(1.0, bbox_size[1] * bbox_size[2])
        nominal_stress_mpa = round(load_n / section_area_mm2, 4)

        fem_setup = {
            "run_id": manifest.run_id,
            "solver": "CalculiX",
            "analysis_type": sim_spec.analysis_type,
            "material": material,
            "youngs_modulus_mpa": youngs_mpa,
            "loads": sim_spec.loads,
            "fixtures": sim_spec.fixtures,
            "mesh": sim_spec.mesh.model_dump(mode="json"),
            "estimated_nominal_stress_mpa": nominal_stress_mpa,
            "status": "configured",
        }
        fem_path = (artifacts_dir / "fem_setup.json").resolve()
        fem_path.write_text(json.dumps(fem_setup, indent=2), encoding="utf-8")

        fem_ref = ArtifactRef(
            kind="fem_setup",
            path=str(fem_path),
            run_id=manifest.run_id,
            sha256=_sha256_file(fem_path),
            size_bytes=fem_path.stat().st_size,
        )
        if state.thread_id:
            memory_store.register_artifacts(state.thread_id, [fem_ref])

        updated_exported = dict(manifest.exported)
        updated_exported["fem_setup"] = str(fem_path)
        updated_metrics = dict(manifest.metrics)
        updated_metrics["fem_nominal_stress_mpa"] = nominal_stress_mpa
        updated_manifest = manifest.model_copy(
            update={"exported": updated_exported, "metrics": updated_metrics}
        )

        return {
            "sim_spec": sim_spec,
            "latest_manifest": updated_manifest,
            "artifacts": list(state.artifacts) + [fem_ref],
            "approval_required": False,
            "approval_reason": "",
            "messages": [
                AIMessage(
                    content=(
                        f"Simulation: Configured CalculiX {sim_spec.analysis_type} FEM setup "
                        f"(nominal stress ~{nominal_stress_mpa} MPa)."
                    )
                )
            ],
        }

    return simulation_node
