"""Phase 03 tests for ProjectMemoryStore and strict-msgpack SqliteSaver checkpointer."""

from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, StateGraph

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
from backend.memory.checkpointer import build_sqlite_checkpointer
from backend.memory.store import ProjectMemoryStore


def test_project_memory_store_crud(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.sqlite"
    with ProjectMemoryStore(db_path=db_path) as store:
        # Conventions insert + update
        store.set_convention("units", "mm")
        store.set_convention("default_exports", ["step", "stl", "glb"])
        assert store.get_convention("units") == "mm"
        store.set_convention("units", "cm")
        convs = store.get_conventions()
        assert convs["units"] == "cm"
        assert convs["default_exports"] == ["step", "stl", "glb"]

        # Failure lessons record + search
        lesson_id_1 = store.record_failure_lesson(
            job_id="job-100",
            agent="cad_coder",
            error_signature="Part.OCCError: BRep_API command not done",
            fix_note="Ensure boolean cut cylinder extends beyond top and bottom faces.",
        )
        lesson_id_2 = store.record_failure_lesson(
            job_id="job-101",
            agent="sim_engineer",
            error_signature="Gmsh mesh generation failed on thin rib",
            fix_note="Reduce mesh_size_mm below minimum wall thickness.",
        )
        assert lesson_id_1 > 0 and lesson_id_2 > lesson_id_1

        occ_hits = store.search_lessons(query="BRep_API")
        assert len(occ_hits) == 1
        assert occ_hits[0]["agent"] == "cad_coder"

        sim_hits = store.search_lessons(agent="sim_engineer")
        assert len(sim_hits) == 1
        assert "Gmsh" in sim_hits[0]["error_signature"]

        # Artifact registry
        refs = [
            ArtifactRef(
                kind="step",
                path=str(tmp_path / "model.step"),
                run_id="run-1",
                sha256="a" * 64,
                size_bytes=1024,
            ),
            ArtifactRef(
                kind="glb",
                path=str(tmp_path / "model.glb"),
                run_id="run-1",
                sha256="b" * 64,
                size_bytes=2048,
            ),
        ]
        inserted = store.register_artifacts("thread-alpha", refs)
        assert len(inserted) == 2

        loaded = store.list_thread_artifacts("thread-alpha")
        assert loaded == refs
        assert store.list_thread_artifacts("thread-alpha", run_id="run-1") == refs
        assert store.list_thread_artifacts("thread-other") == []


def test_sqlite_checkpointer_strict_msgpack_round_trip(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import pytest  # noqa: F401

    checkpoint_db = tmp_path / "checkpoints.sqlite"

    bbox = BoundingBox(min=[0.0, 0.0, 0.0], max=[80.0, 40.0, 6.0], size=[80.0, 40.0, 6.0])
    part_spec = PartSpec(
        job_id="job-ckpt-1",
        units="mm",
        description="80x40x6 bracket",
        params={"length": 80.0, "width": 40.0, "thickness": 6.0},
        exports=["fcstd", "step", "stl", "glb"],
    )
    mesh_spec = MeshSpec(mesh_size_mm=2.0, algorithm="gmsh", element_order="second")
    sim_spec = SimSpec(
        analysis_type="static",
        loads=[{"type": "force", "magnitude_n": 250.0}],
        fixtures=[{"type": "fixed", "face": "Face1"}],
        mesh=mesh_spec,
    )
    cam_spec = CamExportSpec(exports=["step", "stl", "glb"], generate_drawing=True)
    artifact = ArtifactRef(
        kind="glb",
        path="runs/run_ckpt/artifacts/model.glb",
        run_id="run_ckpt",
        sha256="c" * 64,
        size_bytes=4096,
    )
    manifest = RunManifest(
        run_id="run_ckpt",
        run_dir="runs/run_ckpt",
        status="ok",
        backend="mcp",
        bbox=bbox,
        exported={"glb": artifact.path},
        metrics={"volume_mm3": 18728.76},
    )
    task = TaskItem(
        id="t1",
        agent="cad_coder",
        description="Generate bracket",
        status="done",
    )
    verification = VerificationReport(
        passed=True,
        errors=[],
        warnings=[],
        checks={"runner_status_ok": True, "bbox_positive": True},
    )

    def populate_node(state: CADOrchestratorState) -> dict:
        return {
            "messages": [AIMessage(content="Completed CAD build and verification.")],
            "plan": [task],
            "active_spec": part_spec,
            "mesh_spec": mesh_spec,
            "sim_spec": sim_spec,
            "cam_spec": cam_spec,
            "current_script": "def build(doc, spec): pass\n",
            "script_path": "runs/run_ckpt/work/script.py",
            "latest_manifest": manifest,
            "artifacts": [artifact],
            "verification": verification,
            "next_route": "done",
        }

    with caplog.at_level(logging.WARNING, logger="langgraph.checkpoint.serde.jsonplus"):
        saver = build_sqlite_checkpointer(checkpoint_db)
        builder = StateGraph(CADOrchestratorState)
        builder.add_node("populate", populate_node)
        builder.add_edge(START, "populate")
        builder.add_edge("populate", END)
        graph = builder.compile(checkpointer=saver)

        config = {"configurable": {"thread_id": "thread-msgpack-1"}}
        graph.invoke(
            {
                "messages": [HumanMessage(content="Build an 80x40x6 bracket")],
                "user_prompt": "Build an 80x40x6 bracket",
                "thread_id": "thread-msgpack-1",
            },
            config=config,
        )

        # Re-open checkpointer from disk to verify persistence and strict msgpack deserialization
        saver2 = build_sqlite_checkpointer(checkpoint_db)
        graph2 = builder.compile(checkpointer=saver2)
        snapshot = graph2.get_state(config)
        values = snapshot.values

        assert isinstance(values["active_spec"], PartSpec)
        assert isinstance(values["mesh_spec"], MeshSpec)
        assert isinstance(values["sim_spec"], SimSpec)
        assert isinstance(values["cam_spec"], CamExportSpec)
        assert isinstance(values["latest_manifest"], RunManifest)
        assert isinstance(values["verification"], VerificationReport)
        assert isinstance(values["plan"][0], TaskItem)
        assert isinstance(values["artifacts"][0], ArtifactRef)

        assert values["active_spec"] == part_spec
        assert values["mesh_spec"] == mesh_spec
        assert values["sim_spec"] == sim_spec
        assert values["cam_spec"] == cam_spec
        assert values["latest_manifest"] == manifest
        assert values["verification"] == verification
        assert values["plan"] == [task]
        assert values["artifacts"] == [artifact]
        assert len(values["messages"]) == 2

    assert len(caplog.records) == 0, f"Unexpected serde warnings: {[r.getMessage() for r in caplog.records]}"
