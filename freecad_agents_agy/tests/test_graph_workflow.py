"""Phase 04 tests for the 7-agent LangGraph FreeCAD orchestration workflow."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from backend.core.schemas import RunManifest
from backend.graph.llm import LLMProvider
from backend.graph.workflow import build_workflow
from backend.memory.checkpointer import build_sqlite_checkpointer
from backend.memory.store import ProjectMemoryStore


def _run_with_trace(app, initial_state: dict, config: dict) -> tuple[list[str], dict]:
    """Stream graph updates to capture exact node transition order and return final state."""
    trace: list[str] = []
    for event in app.stream(initial_state, config=config, stream_mode="updates"):
        for node_name in event:
            trace.append(node_name)
    snapshot = app.get_state(config)
    return trace, snapshot.values


def test_happy_path_bracket_step_stl(tmp_path: Path) -> None:
    store = ProjectMemoryStore(db_path=tmp_path / "memory.sqlite")
    saver = build_sqlite_checkpointer(db_path=tmp_path / "checkpoints.sqlite")
    app = build_workflow(
        checkpointer=saver,
        memory_store=store,
        llm_provider=LLMProvider(mode="mock"),
        runs_root=Path("runs"),
        prefer_mcp=True,
    )

    prompt = "Create an 80x40x6mm bracket with a 5mm hole and export STEP and STL"
    config = {"configurable": {"thread_id": "test-happy-04"}}
    trace, final_state = _run_with_trace(
        app,
        {
            "messages": [HumanMessage(content=prompt)],
            "user_prompt": prompt,
            "thread_id": "test-happy-04",
        },
        config,
    )

    print(f"\n[HAPPY TRACE] {' -> '.join(trace)} -> END")
    print(f"[HAPPY PLAN] {[(t.id, t.agent, t.status) for t in final_state['plan']]}")
    print(f"[HAPPY ARTIFACTS] {[(a.kind, a.path, a.size_bytes) for a in final_state['artifacts']]}")

    assert trace == ["planner", "cad_builder", "verifier", "planner", "cam_export", "verifier"]
    assert final_state["retry_count"] == 0
    assert final_state["verification"].passed is True
    assert all(t.status == "done" for t in final_state["plan"])

    manifest: RunManifest = final_state["latest_manifest"]
    assert manifest.status == "ok"
    assert manifest.bbox is not None
    assert manifest.bbox.size == pytest.approx([80.0, 40.0, 6.0], abs=1e-2)
    for fmt in ("fcstd", "step", "stl", "glb"):
        assert fmt in manifest.exported
        assert Path(manifest.exported[fmt]).exists()
    store.close()


def test_repair_loop_recovers_and_records_lesson(tmp_path: Path) -> None:
    store = ProjectMemoryStore(db_path=tmp_path / "memory.sqlite")
    saver = build_sqlite_checkpointer(db_path=tmp_path / "checkpoints.sqlite")
    app = build_workflow(
        checkpointer=saver,
        memory_store=store,
        llm_provider=LLMProvider(mode="mock"),
        runs_root=Path("runs"),
        prefer_mcp=True,
    )

    prompt = "Create an 80x40x6mm bracket with a 5mm hole and export STEP and STL"
    broken_script = "def build(doc, spec):\n    raise RuntimeError('Injected deliberate CAD failure on attempt 1')\n"
    config = {"configurable": {"thread_id": "test-repair-04"}}
    trace, final_state = _run_with_trace(
        app,
        {
            "messages": [HumanMessage(content=prompt)],
            "user_prompt": prompt,
            "thread_id": "test-repair-04",
            "current_script": broken_script,
            "max_retries": 3,
        },
        config,
    )

    print(f"\n[REPAIR TRACE] {' -> '.join(trace)} -> END")
    print(f"[REPAIR RETRY_COUNT] {final_state['retry_count']}")
    lessons = store.search_lessons(agent="cad_builder")
    print(f"[REPAIR LESSONS] {lessons}")

    assert "repair" in trace
    assert trace == [
        "planner",
        "cad_builder",
        "verifier",
        "repair",
        "cad_builder",
        "verifier",
        "planner",
        "cam_export",
        "verifier",
    ]
    assert final_state["retry_count"] == 1
    assert final_state["retry_count"] <= final_state["max_retries"]
    assert final_state["verification"].passed is True
    assert all(t.status == "done" for t in final_state["plan"])
    assert len(lessons) >= 1
    assert "Injected deliberate CAD failure" in lessons[0]["error_signature"]
    store.close()


def test_thread_resume_from_sqlite_without_warnings(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    memory_db = tmp_path / "memory.sqlite"
    ckpt_db = tmp_path / "checkpoints.sqlite"
    runs_dir = Path("runs")

    prompt = "Create an 80x40x6mm bracket with a 5mm hole and export STEP and STL"
    config = {"configurable": {"thread_id": "test-thread-04"}}

    with caplog.at_level(logging.WARNING, logger="langgraph.checkpoint.serde.jsonplus"):
        store1 = ProjectMemoryStore(db_path=memory_db)
        saver1 = build_sqlite_checkpointer(db_path=ckpt_db)
        app1 = build_workflow(
            checkpointer=saver1,
            memory_store=store1,
            llm_provider=LLMProvider(mode="mock"),
            runs_root=runs_dir,
            prefer_mcp=True,
        )
        app1.invoke(
            {
                "messages": [HumanMessage(content=prompt)],
                "user_prompt": prompt,
                "thread_id": "test-thread-04",
            },
            config=config,
        )
        store1.close()

        # Reload graph & SQLite checkpointer fresh from disk
        store2 = ProjectMemoryStore(db_path=memory_db)
        saver2 = build_sqlite_checkpointer(db_path=ckpt_db)
        app2 = build_workflow(
            checkpointer=saver2,
            memory_store=store2,
            llm_provider=LLMProvider(mode="mock"),
            runs_root=runs_dir,
            prefer_mcp=True,
        )
        reloaded = app2.get_state(config).values
        print(f"\n[RESUME THREAD] plan={len(reloaded['plan'])}, artifacts={len(reloaded['artifacts'])}")

        assert len(reloaded["plan"]) == 2
        assert all(t.status == "done" for t in reloaded["plan"])
        assert isinstance(reloaded["latest_manifest"], RunManifest)
        assert reloaded["latest_manifest"].status == "ok"
        assert len(reloaded["artifacts"]) >= 4
        assert len(store2.list_thread_artifacts("test-thread-04")) >= 4
        store2.close()

    assert len(caplog.records) == 0, f"Unexpected serde warnings: {[r.getMessage() for r in caplog.records]}"
