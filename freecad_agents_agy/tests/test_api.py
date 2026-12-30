"""Phase 05 tests for FastAPI endpoints, SSE streaming, memory CRUD, and artifact serving."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.main import create_app


def _parse_sse_events(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    current_event = "message"
    data_lines: list[str] = []
    for line in raw_text.splitlines():
        if line.startswith("event:"):
            current_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
        elif line.strip() == "" and data_lines:
            payload = json.loads("\n".join(data_lines))
            events.append((current_event, payload))
            current_event = "message"
            data_lines = []
    if data_lines:
        events.append((current_event, json.loads("\n".join(data_lines))))
    return events


def test_api_health_memory_stream_thread_and_artifacts(tmp_path: Path) -> None:
    app = create_app(
        memory_db=tmp_path / "memory.sqlite",
        checkpoint_db=tmp_path / "checkpoints.sqlite",
        runs_root=Path("runs"),
        llm_mode="mock",
    )
    client = TestClient(app)

    # 1. GET /api/health
    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    health = health_resp.json()
    print(f"\n[HEALTH] {health}")
    assert health["status"] == "ok"
    assert "mcp_reachable" in health
    assert health["mcp_port"] == 9875
    assert health["llm_mode"] == "mock"

    # 2. PUT + GET /api/memory/conventions
    put_resp = client.put(
        "/api/memory/conventions",
        json={"conventions": {"units": "mm", "tolerance_mm": 0.01, "default_material": "Aluminum-6061"}},
    )
    assert put_resp.status_code == 200
    get_resp = client.get("/api/memory/conventions")
    assert get_resp.status_code == 200
    conventions = get_resp.json()["conventions"]
    assert conventions["units"] == "mm"
    assert conventions["tolerance_mm"] == 0.01
    assert conventions["default_material"] == "Aluminum-6061"

    # 3. POST /api/runs/stream SSE events
    thread_id = "api-test-thread-05"
    stream_resp = client.post(
        "/api/runs/stream",
        json={
            "thread_id": thread_id,
            "prompt": "Create an 80x40x6mm bracket with a 5mm hole and export STEP and STL",
            "prefer_mcp": True,
        },
    )
    assert stream_resp.status_code == 200
    assert "text/event-stream" in stream_resp.headers["content-type"]

    events = _parse_sse_events(stream_resp.text)
    event_names = [name for name, _ in events]
    print(f"[SSE EVENTS] {event_names}")
    assert "node_start" in event_names
    assert "node_end" in event_names
    assert "plan_updated" in event_names
    assert "artifact_created" in event_names
    assert "verification_result" in event_names
    assert "run_completed" in event_names

    completed_payload = next(payload for name, payload in events if name == "run_completed")
    run_id = completed_payload["state"]["latest_manifest"]["run_id"]
    print(f"[STREAM RUN_ID] {run_id}")

    # 4. GET /api/threads/{thread_id}
    thread_resp = client.get(f"/api/threads/{thread_id}")
    assert thread_resp.status_code == 200
    thread_state = thread_resp.json()
    assert thread_state["thread_id"] == thread_id
    assert len(thread_state["plan"]) == 2
    assert all(t["status"] == "done" for t in thread_state["plan"])
    assert len(thread_state["artifacts"]) >= 4

    # 5. GET /api/artifacts/{run_id}/model.stl + path traversal rejection
    stl_resp = client.get(f"/api/artifacts/{run_id}/model.stl")
    assert stl_resp.status_code == 200
    assert len(stl_resp.content) > 0

    glb_resp = client.get(f"/api/artifacts/{run_id}/model.glb")
    assert glb_resp.status_code == 200
    assert len(glb_resp.content) > 0

    traversal_1 = client.get(f"/api/artifacts/{run_id}/../../etc/passwd")
    assert traversal_1.status_code in (400, 404)

    traversal_2 = client.get(f"/api/artifacts/{run_id}/..%2F..%2Fetc%2Fpasswd")
    assert traversal_2.status_code in (400, 404)

    # 6. GET /api/memory/lessons
    lessons_resp = client.get("/api/memory/lessons")
    assert lessons_resp.status_code == 200
    assert isinstance(lessons_resp.json()["lessons"], list)


def test_api_hitl_approval_resume(tmp_path: Path) -> None:
    app = create_app(
        memory_db=tmp_path / "memory.sqlite",
        checkpoint_db=tmp_path / "checkpoints.sqlite",
        runs_root=Path("runs"),
        llm_mode="mock",
    )
    client = TestClient(app)

    thread_id = "api-hitl-thread-05"
    # Fine 1.5mm mesh triggers simulation HITL approval gate
    resp = client.post(
        "/api/runs",
        json={
            "thread_id": thread_id,
            "prompt": "Create an 80x40x6mm bracket with a 5mm hole, fine 1.5mm mesh, run static FEM stress simulation and export STL",
            "prefer_mcp": True,
        },
    )
    assert resp.status_code == 200
    paused = resp.json()
    print(f"\n[HITL PAUSED] interrupted={paused['interrupted']} interrupts={paused['interrupts']}")
    assert paused["interrupted"] is True
    assert paused["approval_required"] is True

    approve_resp = client.post(
        f"/api/threads/{thread_id}/approve",
        json={"approved": True, "note": "Proceed with CalculiX solve"},
    )
    assert approve_resp.status_code == 200
    resumed = approve_resp.json()
    print(f"[HITL RESUMED] interrupted={resumed['interrupted']} plan={[(t['agent'], t['status']) for t in resumed['plan']]}")
    assert resumed["interrupted"] is False
    assert all(t["status"] == "done" for t in resumed["plan"])
    assert any(a["kind"] == "fem_setup" for a in resumed["artifacts"])
