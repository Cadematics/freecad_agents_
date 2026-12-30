"""Tests for Phase 01 canonical schemas, settings, and LangGraph state."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError

from backend.core.config import Settings
from backend.core.schemas import (
    ArtifactRef,
    BoundingBox,
    CamExportSpec,
    MeshSpec,
    PartSpec,
    RunManifest,
    SimSpec,
    TaskItem,
    VerificationReport,
)
from backend.graph.state import CADOrchestratorState


def test_settings_defaults() -> None:
    cfg = Settings()
    assert cfg.FREECAD_MCP_HOST == "127.0.0.1"
    assert cfg.FREECAD_MCP_PORT == 9875
    assert cfg.FREECAD_MCP_TIMEOUT_S == 60
    assert cfg.FREECAD_FLATPAK_APP_ID == "org.freecad.FreeCAD"
    assert str(cfg.RUNS_ROOT) == "runs"
    assert str(cfg.CHECKPOINT_DB) == "runs/checkpoints.sqlite"
    assert str(cfg.MEMORY_DB) == "runs/memory.sqlite"
    assert cfg.DEFAULT_MAX_RETRIES == 3


def test_all_schemas_round_trip_json() -> None:
    bbox = BoundingBox(min=[0.0, 0.0, 0.0], max=[100.0, 50.0, 10.0], size=[100.0, 50.0, 10.0])
    assert BoundingBox.model_validate_json(bbox.model_dump_json()) == bbox

    part_spec = PartSpec(
        job_id="job-001",
        units="mm",
        description="L-bracket with two mounting holes",
        params={"length": 100.0, "width": 50.0, "thickness": 10.0},
        exports=["step", "stl", "glb", "fcstd"],
        constraints={"min_wall_thickness_mm": 3.0},
    )
    assert PartSpec.model_validate_json(part_spec.model_dump_json()) == part_spec

    mesh_spec = MeshSpec(
        mesh_size_mm=2.5,
        algorithm="gmsh",
        element_order="second",
        patch_groups={"fixed_face": "Face1"},
    )
    assert MeshSpec.model_validate_json(mesh_spec.model_dump_json()) == mesh_spec

    sim_spec = SimSpec(
        analysis_type="static",
        material={"name": "Aluminum-6061", "youngs_modulus_mpa": 68900.0},
        loads=[{"type": "force", "magnitude_n": 500.0, "direction": [0, 0, -1]}],
        fixtures=[{"type": "fixed", "face": "Face1"}],
        mesh=mesh_spec,
    )
    assert SimSpec.model_validate_json(sim_spec.model_dump_json()) == sim_spec

    cam_spec = CamExportSpec(
        exports=["step", "stl", "glb"],
        generate_drawing=True,
        drawing_views=["front", "top", "iso"],
        cam_post_processor="grbl",
    )
    assert CamExportSpec.model_validate_json(cam_spec.model_dump_json()) == cam_spec

    artifact = ArtifactRef(
        kind="glb",
        path="runs/run_001/model.glb",
        run_id="run_001",
        sha256="a" * 64,
        size_bytes=4096,
    )
    assert ArtifactRef.model_validate_json(artifact.model_dump_json()) == artifact

    manifest = RunManifest(
        run_id="run_001",
        run_dir="runs/run_001",
        status="ok",
        backend="mcp",
        bbox=bbox,
        exported={"glb": "runs/run_001/model.glb"},
        metrics={"volume_mm3": 50000.0},
        stderr="",
        returncode=0,
        timed_out=False,
    )
    assert RunManifest.model_validate_json(manifest.model_dump_json()) == manifest

    task = TaskItem(
        id="t1",
        agent="cad_coder",
        description="Generate parametric bracket script",
        status="pending",
        depends_on=[],
    )
    assert TaskItem.model_validate_json(task.model_dump_json()) == task

    report = VerificationReport(
        passed=True,
        errors=[],
        warnings=["Fillet radius close to thickness"],
        checks={"bbox_nonzero": True, "exported_glb": True},
    )
    assert VerificationReport.model_validate_json(report.model_dump_json()) == report

    state = CADOrchestratorState(
        messages=[HumanMessage(content="Create a bracket"), AIMessage(content="Planning...")],
        user_prompt="Create a bracket",
        thread_id="thread-1",
        plan=[task],
        active_spec=part_spec,
        mesh_spec=mesh_spec,
        sim_spec=sim_spec,
        cam_spec=cam_spec,
        current_script="import FreeCAD\n",
        script_path="runs/run_001/script.py",
        latest_manifest=manifest,
        artifacts=[artifact],
        verification=report,
        validation_errors=[],
        retry_count=0,
        max_retries=3,
        next_route="cad_coder",
        approval_required=False,
        approval_reason="",
    )
    dumped = state.model_dump_json()
    restored = CADOrchestratorState.model_validate_json(dumped)
    assert restored.user_prompt == state.user_prompt
    assert restored.thread_id == state.thread_id
    assert restored.active_spec == state.active_spec
    assert restored.mesh_spec == state.mesh_spec
    assert restored.sim_spec == state.sim_spec
    assert restored.cam_spec == state.cam_spec
    assert restored.latest_manifest == state.latest_manifest
    assert restored.artifacts == state.artifacts
    assert restored.verification == state.verification
    assert restored.plan == state.plan
    assert len(restored.messages) == 2


def test_invalid_units_and_status_raise_validation_error() -> None:
    with pytest.raises(ValidationError):
        PartSpec(description="Bad units part", units="lightyears")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        RunManifest(
            run_id="r1",
            run_dir="runs/r1",
            status="crashed",  # type: ignore[arg-type]
            backend="mcp",
        )

    with pytest.raises(ValidationError):
        RunManifest(
            run_id="r2",
            run_dir="runs/r2",
            status="ok",
            backend="invalid_backend",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        TaskItem(
            id="t2",
            agent="verifier",
            description="Invalid task status",
            status="unknown",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        SimSpec(analysis_type="quantum")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        BoundingBox(min=[0.0, 0.0], max=[1.0, 1.0, 1.0], size=[1.0, 1.0, 1.0])
