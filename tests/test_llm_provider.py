"""Tests for LLMProvider live mode, fallback logging/surfacing, and multi-hole PartSpec parsing."""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage

from backend.api.main import create_app
from backend.core.schemas import PartSpec
from backend.graph.llm import (
    LLMProvider,
    _extract_python_block,
    _parse_dimensions_from_prompt,
    build_parametric_script,
)
from backend.graph.workflow import build_workflow
from backend.mcp_bridge.executor import run_freecad_job, validate_script_safety
from backend.memory.checkpointer import build_sqlite_checkpointer
from backend.memory.store import ProjectMemoryStore


class _FakeLiveModel:
    """Minimal fake LangChain chat model returning scripted responses or raising errors."""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    def invoke(self, prompt: str) -> Any:
        self.prompts.append(prompt)
        if not self._responses:
            raise RuntimeError("No scripted response left")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(content=item)


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    ev = "message"
    data_lines: list[str] = []
    for line in raw_text.splitlines():
        if line.startswith("event:"):
            ev = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
        elif line.strip() == "" and data_lines:
            events.append((ev, json.loads("\n".join(data_lines))))
            ev = "message"
            data_lines = []
    if data_lines:
        events.append((ev, json.loads("\n".join(data_lines))))
    return events


def test_parse_two_4mm_corner_holes_and_build_geometry() -> None:
    prompt = "Create a 60x30x8mm mounting plate with two 4mm corner holes and export STEP and STL"
    params = _parse_dimensions_from_prompt(prompt)

    assert params["length"] == 60.0
    assert params["width"] == 30.0
    assert params["thickness"] == 8.0
    assert params["hole_count"] == 2
    assert params["hole_diameter"] == 4.0
    assert params["hole_radius"] == 2.0
    assert params["hole_pattern"] == "corner"
    assert len(params["hole_positions"]) == 2
    assert params["hole_positions"][0] != params["hole_positions"][1]

    spec = PartSpec(
        description=prompt,
        params=params,
        exports=["step", "stl", "fcstd", "glb"],
    )
    script = build_parametric_script(spec)
    assert validate_script_safety(script) == []

    manifest, _ = run_freecad_job(spec=spec, script_code=script, prefer_mcp=True)
    assert manifest.status == "ok", manifest.stderr
    assert manifest.bbox is not None
    assert manifest.bbox.size == pytest.approx([60.0, 30.0, 8.0], abs=1e-2)

    expected_vol = 60.0 * 30.0 * 8.0 - 2.0 * math.pi * (2.0 ** 2) * 8.0
    assert manifest.metrics["volume_mm3"] == pytest.approx(expected_vol, rel=1e-2)


def test_extract_python_block_handles_py_fence_and_multiple_blocks() -> None:
    raw = (
        "Here is an explanation:\n"
        "```bash\necho hello\n```\n"
        "```py\n"
        "def build(doc, spec):\n"
        "    import Part\n"
        "    obj = doc.addObject('Part::Feature', 'P')\n"
        "    obj.Shape = Part.makeBox(10, 10, 5)\n"
        "    doc.recompute()\n"
        "    return obj\n"
        "```\n"
    )
    code = _extract_python_block(raw)
    assert code.startswith("def build(doc, spec):")
    assert "echo hello" not in code


def test_live_llm_workflow_uses_live_planner_and_cad_script(tmp_path: Path) -> None:
    live_plan_json = json.dumps(
        {
            "params": {
                "length": 60.0,
                "width": 30.0,
                "thickness": 8.0,
                "hole_count": 2,
                "hole_diameter": 4.0,
                "hole_radius": 2.0,
                "hole_pattern": "corner",
                "hole_edge_offset": 6.0,
                "hole_positions": [[6.0, 6.0], [54.0, 24.0]],
            },
            "features": ["60x30x8mm mounting plate", "two 4mm diameter corner holes"],
            "exports": ["step", "stl", "fcstd", "glb"],
            "needs_mesh": False,
            "needs_sim": False,
            "needs_drawing": False,
            "needs_cam": False,
        }
    )
    live_cad_script = (
        "```python\n"
        '"""LIVE_LLM_GENERATED_CORNER_HOLES_SCRIPT"""\n'
        "def build(doc, spec):\n"
        "    import FreeCAD\n"
        "    import Part\n"
        "    params = spec.get('params', {}) if isinstance(spec, dict) else {}\n"
        "    L = float(params.get('length', 60.0))\n"
        "    W = float(params.get('width', 30.0))\n"
        "    T = float(params.get('thickness', 8.0))\n"
        "    r = float(params.get('hole_radius', 2.0))\n"
        "    positions = params.get('hole_positions', [[6.0, 6.0], [54.0, 24.0]])\n"
        "    shape = Part.makeBox(L, W, T)\n"
        "    for x, y in positions:\n"
        "        cyl = Part.makeCylinder(r, T + 2.0, FreeCAD.Vector(float(x), float(y), -1.0), FreeCAD.Vector(0, 0, 1))\n"
        "        shape = shape.cut(cyl)\n"
        "    obj = doc.addObject('Part::Feature', 'MountingPlate')\n"
        "    obj.Shape = shape\n"
        "    doc.recompute()\n"
        "    return obj\n"
        "```\n"
    )
    fake_model = _FakeLiveModel([live_plan_json, live_cad_script])
    provider = LLMProvider(
        mode="live",
        live_model=fake_model,
        provider_name="openai",
        model_name="gpt-4o-mini",
    )

    app = create_app(
        memory_db=tmp_path / "memory.sqlite",
        checkpoint_db=tmp_path / "checkpoints.sqlite",
        runs_root=Path("runs"),
        llm_provider=provider,
    )
    client = TestClient(app)

    health = client.get("/api/health").json()
    assert health["llm_mode"] == "live"
    assert health["llm_provider"] == "openai"
    assert health["llm_model"] == "gpt-4o-mini"
    assert health["live_llm_configured"] is True
    assert health["fallback_reason"] == ""

    prompt = "Create a 60x30x8mm mounting plate with two 4mm corner holes and export STEP and STL"
    resp = client.post(
        "/api/runs/stream",
        json={"thread_id": "live-corner-plate", "prompt": prompt, "prefer_mcp": True},
    )
    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    event_names = [name for name, _ in events]
    assert "llm_warning" not in event_names

    completed = next(payload for name, payload in events if name == "run_completed")
    assert completed["live_llm_used"] is True
    assert completed["llm_provider"] == "openai"
    assert completed["llm_model"] == "gpt-4o-mini"
    assert completed["fallback_reason"] == ""

    state = completed["state"]
    assert "LIVE_LLM_GENERATED_CORNER_HOLES_SCRIPT" in state["current_script"]
    assert state["active_spec"]["params"]["hole_count"] == 2
    assert state["active_spec"]["params"]["hole_radius"] == 2.0
    assert state["active_spec"]["params"]["hole_pattern"] == "corner"

    manifest = state["latest_manifest"]
    assert manifest["live_llm_used"] is True
    assert manifest["llm_provider"] == "openai"
    assert manifest["llm_model"] == "gpt-4o-mini"
    assert manifest["fallback_reason"] == ""
    assert len(fake_model.prompts) == 2

    disk_script = Path(state["script_path"]).read_text(encoding="utf-8")
    assert "LIVE_LLM_GENERATED_CORNER_HOLES_SCRIPT" in disk_script


def test_live_llm_exception_logs_fallback_and_emits_sse_warning(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_model = _FakeLiveModel(
        [
            RuntimeError("Upstream auth error for token sk-secret1234567890"),
            RuntimeError("RateLimitError: quota exceeded"),
        ]
    )
    provider = LLMProvider(
        mode="live",
        live_model=fake_model,
        provider_name="openai",
        model_name="gpt-4o-mini",
    )

    app = create_app(
        memory_db=tmp_path / "memory.sqlite",
        checkpoint_db=tmp_path / "checkpoints.sqlite",
        runs_root=Path("runs"),
        llm_provider=provider,
    )
    client = TestClient(app)

    with caplog.at_level(logging.WARNING, logger="backend.graph.llm"):
        resp = client.post(
            "/api/runs/stream",
            json={
                "thread_id": "live-fallback-thread",
                "prompt": "Create a 60x30x8mm mounting plate with two 4mm corner holes and export STEP and STL",
                "prefer_mcp": True,
            },
        )
    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    warnings = [payload for name, payload in events if name == "llm_warning"]
    assert len(warnings) >= 1
    assert any(w["llm_fallback"] is True and w["llm_provider"] == "openai" for w in warnings)

    completed = next(payload for name, payload in events if name == "run_completed")
    assert completed["live_llm_used"] is False
    assert "RateLimitError" in completed["fallback_reason"]
    assert "sk-secret1234567890" not in completed["fallback_reason"]
    assert completed["state"]["latest_manifest"]["live_llm_used"] is False
    assert completed["state"]["latest_manifest"]["fallback_reason"] != ""
    assert any("Live LLM fallback" in w for w in completed["state"]["verification"]["warnings"])

    fallback_records = [r for r in caplog.records if getattr(r, "llm_fallback", False) is True]
    assert len(fallback_records) == 2
    for rec in fallback_records:
        assert "sk-secret1234567890" not in rec.getMessage()


def test_live_mode_missing_credentials_surfaces_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    for env_key in (
        "LLM_PROVIDER",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "ANTHROPIC_API_KEY",
        "OLLAMA_BASE_URL",
    ):
        monkeypatch.delenv(env_key, raising=False)

    provider = LLMProvider(mode="live")
    assert provider.is_live_configured is False
    assert "no provider credentials found" in provider.config_error.lower()

    store = ProjectMemoryStore(db_path=tmp_path / "memory.sqlite")
    saver = build_sqlite_checkpointer(db_path=tmp_path / "checkpoints.sqlite")
    wf = build_workflow(
        checkpointer=saver,
        memory_store=store,
        llm_provider=provider,
        runs_root=Path("runs"),
        prefer_mcp=True,
    )
    config = {"configurable": {"thread_id": "missing-creds-thread"}}
    with caplog.at_level(logging.WARNING, logger="backend.graph.llm"):
        wf.invoke(
            {
                "messages": [HumanMessage(content="Create a 60x30x8mm plate with two 4mm corner holes")],
                "user_prompt": "Create a 60x30x8mm plate with two 4mm corner holes",
                "thread_id": "missing-creds-thread",
            },
            config=config,
        )
    snap = wf.get_state(config).values
    assert snap["live_llm_used"] is False
    assert "no provider credentials found" in snap["fallback_reason"].lower()
    assert snap["latest_manifest"].live_llm_used is False
    assert any(getattr(r, "llm_fallback", False) for r in caplog.records)
    store.close()


def test_live_llm_unsafe_script_blocked_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    unsafe_script = "```python\nimport subprocess\ndef build(doc, spec):\n    subprocess.run(['id'])\n```\n"
    provider = LLMProvider(
        mode="live",
        live_model=_FakeLiveModel([unsafe_script]),
        provider_name="openai",
        model_name="gpt-4o-mini",
    )
    spec = PartSpec(description="60x30x8mm plate", params={"length": 60.0, "width": 30.0, "thickness": 8.0})
    with caplog.at_level(logging.WARNING, logger="backend.graph.llm"):
        res = provider.generate_cad_script_with_meta(spec)

    assert res["live_llm_used"] is False
    assert res["llm_fallback"] is True
    assert "AST security guard" in res["fallback_reason"]
    assert validate_script_safety(res["script"]) == []
    assert any(getattr(r, "llm_fallback", False) for r in caplog.records)


def test_live_llm_propose_repair_uses_live_model_and_logs_fallback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    repaired_script = (
        "```python\n"
        "def build(doc, spec):\n"
        "    import FreeCAD, Part\n"
        "    obj = doc.addObject('Part::Feature', 'Fixed')\n"
        "    obj.Shape = Part.makeBox(60.0, 30.0, 8.0)\n"
        "    doc.recompute()\n"
        "    return obj\n"
        "```\n"
    )
    spec = PartSpec(description="60x30x8mm plate", params={"length": 60.0, "width": 30.0, "thickness": 8.0})

    ok_provider = LLMProvider(
        mode="live",
        live_model=_FakeLiveModel([repaired_script]),
        provider_name="openai",
        model_name="gpt-4o-mini",
    )
    ok_res = ok_provider.propose_repair(spec, "def build(doc, spec): bad", ["SyntaxError"])
    assert ok_res["live_llm_used"] is True
    assert ok_res["llm_fallback"] is False
    assert ok_res["fallback_reason"] == ""
    assert "Fixed" in ok_res["patched_script"]

    fail_provider = LLMProvider(
        mode="live",
        live_model=_FakeLiveModel([RuntimeError("timeout talking to openai")]),
        provider_name="openai",
        model_name="gpt-4o-mini",
    )
    with caplog.at_level(logging.WARNING, logger="backend.graph.llm"):
        fail_res = fail_provider.propose_repair(spec, "def build(doc, spec): bad", ["SyntaxError"])
    assert fail_res["live_llm_used"] is False
    assert fail_res["llm_fallback"] is True
    assert "timeout talking to openai" in fail_res["fallback_reason"]
    assert any(getattr(r, "llm_fallback", False) for r in caplog.records)


def test_static_validation_rejects_vector_uppercase_z_and_boundbox_guards(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad_vector_z_script = (
        "```python\n"
        "def build(doc, spec):\n"
        "    import FreeCAD, Part\n"
        "    v = FreeCAD.Vector(100.0, 30.0, 4.0)\n"
        "    shape = Part.makeBox(v.x, v.y, v.Z)\n"
        "    obj = doc.addObject('Part::Feature', 'Pipe')\n"
        "    obj.Shape = shape\n"
        "    doc.recompute()\n"
        "    return obj\n"
        "```\n"
    )
    bad_boundbox_guard_script = (
        "```python\n"
        "def build(doc, spec):\n"
        "    import FreeCAD, Part\n"
        "    shape = Part.makeCylinder(15.0, 100.0)\n"
        "    actual = shape.BoundBox\n"
        "    if abs(actual.ZLength - 4.0) > 0.01:\n"
        "        raise ValueError('BoundingBox mismatch')\n"
        "    obj = doc.addObject('Part::Feature', 'Pipe')\n"
        "    obj.Shape = shape\n"
        "    doc.recompute()\n"
        "    return obj\n"
        "```\n"
    )
    spec = PartSpec(
        description="Create a hollow cylindrical pipe 100mm long, 30mm outer diameter, 22mm inner diameter",
        params={"shape_type": "hollow_cylinder", "length": 100.0, "outer_diameter": 30.0, "inner_diameter": 22.0},
    )

    p1 = LLMProvider(
        mode="live",
        live_model=_FakeLiveModel([bad_vector_z_script]),
        provider_name="openai",
        model_name="gpt-4o-mini",
    )
    with caplog.at_level(logging.WARNING, logger="backend.graph.llm"):
        res1 = p1.generate_cad_script_with_meta(spec)
    assert res1["live_llm_used"] is False
    assert res1["llm_fallback"] is True
    assert "lowercase '.z'" in res1["fallback_reason"]
    assert "v.Z" not in res1["script"]

    p2 = LLMProvider(
        mode="live",
        live_model=_FakeLiveModel([bad_boundbox_guard_script]),
        provider_name="openai",
        model_name="gpt-4o-mini",
    )
    with caplog.at_level(logging.WARNING, logger="backend.graph.llm"):
        res2 = p2.generate_cad_script_with_meta(spec)
    assert res2["live_llm_used"] is False
    assert res2["llm_fallback"] is True
    assert "BoundBox" in res2["fallback_reason"]
    assert "raise ValueError" not in res2["script"]


def test_hollow_pipe_cross_drilled_hole_parsing_verification_and_repair(tmp_path: Path) -> None:
    prompt = (
        "Create a hollow cylindrical pipe 100mm long, 30mm outer diameter, 22mm inner diameter, "
        "with a 10mm cross-drilled hole through the midpoint perpendicular to the pipe axis"
    )
    params = _parse_dimensions_from_prompt(prompt)
    assert params["shape_type"] == "hollow_cylinder"
    assert params["length"] == 100.0
    assert params["outer_diameter"] == 30.0
    assert params["inner_diameter"] == 22.0
    assert params["cross_hole_diameter"] == 10.0
    assert params["cross_hole_radius"] == 5.0
    assert params["cross_hole_axis"] == "x"
    assert params["cross_hole_z"] == 50.0
    assert "width" not in params
    assert "thickness" not in params

    # Inject a broken script with Base.Vector.Z + bogus BoundBox guard to confirm repair recovers cleanly
    broken_script = (
        "def build(doc, spec):\n"
        "    import FreeCAD, Part\n"
        "    shape = Part.makeCylinder(15.0, 100.0)\n"
        "    expected_bounding_box = FreeCAD.Vector(100.0, 30.0, 4.0)\n"
        "    actual = shape.BoundBox\n"
        "    if abs(actual.ZLength - expected_bounding_box.Z) > 0.01:\n"
        "        raise ValueError('bad bbox')\n"
        "    obj = doc.addObject('Part::Feature', 'Pipe')\n"
        "    obj.Shape = shape\n"
        "    doc.recompute()\n"
        "    return obj\n"
    )
    store = ProjectMemoryStore(db_path=tmp_path / "memory.sqlite")
    saver = build_sqlite_checkpointer(db_path=tmp_path / "checkpoints.sqlite")
    wf = build_workflow(
        checkpointer=saver,
        memory_store=store,
        llm_provider=LLMProvider(mode="mock"),
        runs_root=Path("runs"),
        prefer_mcp=True,
    )
    config = {"configurable": {"thread_id": "pipe-repair-thread"}}
    wf.invoke(
        {
            "messages": [HumanMessage(content=prompt)],
            "user_prompt": prompt,
            "thread_id": "pipe-repair-thread",
            "current_script": broken_script,
            "max_retries": 3,
        },
        config=config,
    )
    final_state = wf.get_state(config).values
    assert final_state["retry_count"] == 1
    assert final_state["verification"].passed is True
    assert all(t.status == "done" for t in final_state["plan"])
    manifest = final_state["latest_manifest"]
    assert manifest.status == "ok"
    assert manifest.bbox is not None
    assert sorted(manifest.bbox.size) == pytest.approx([30.0, 30.0, 100.0], abs=0.5)

    # Volume must be strictly less than a hollow pipe without cross-drilled hole (pi*(15^2 - 11^2)*100 ~= 32672.6 mm^3)
    unpierced_pipe_vol = math.pi * (15.0 ** 2 - 11.0 ** 2) * 100.0
    assert manifest.metrics["volume_mm3"] < unpierced_pipe_vol - 400.0
    store.close()

