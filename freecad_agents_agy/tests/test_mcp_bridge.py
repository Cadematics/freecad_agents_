"""Phase 02 tests for FreeCAD MCP bridge, verifier, and Flatpak headless fallback."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.schemas import PartSpec
from backend.mcp_bridge.client import FreeCADMCPClient
from backend.mcp_bridge.executor import run_freecad_job
from backend.mcp_bridge.verifier import verify_run

SAMPLE_BRACKET_PATH = Path("examples/sample_bracket.py")


def test_live_mcp_ping_and_version() -> None:
    client = FreeCADMCPClient()
    res = client.ping()
    print(f"\n[MCP PING] {res}")
    assert res["ok"] is True, f"Expected live FreeCAD MCP server on 127.0.0.1:9875: {res}"
    assert res["version"], "Expected non-empty FreeCAD version string"


def test_live_mcp_sample_bracket_execution() -> None:
    script_code = SAMPLE_BRACKET_PATH.read_text(encoding="utf-8")
    spec = PartSpec(
        job_id="bracket-mcp-test",
        units="mm",
        description="80x40x6 mm bracket with 5 mm radius through-hole",
        params={"length": 80.0, "width": 40.0, "thickness": 6.0, "hole_radius": 5.0},
        exports=["fcstd", "step", "stl", "glb"],
    )

    manifest, artifacts = run_freecad_job(spec=spec, script_code=script_code, prefer_mcp=True)
    print(f"\n[MCP RUN_ID] {manifest.run_id}")
    print(f"[MCP MANIFEST]\n{manifest.model_dump_json(indent=2)}")

    assert manifest.backend == "mcp"
    assert manifest.status == "ok", f"MCP run failed: {manifest.stderr}"
    assert manifest.bbox is not None
    assert manifest.bbox.size == pytest.approx([80.0, 40.0, 6.0], abs=1e-3)
    for fmt in ("fcstd", "step", "stl", "glb"):
        assert fmt in manifest.exported
        assert Path(manifest.exported[fmt]).exists()
        assert Path(manifest.exported[fmt]).stat().st_size > 0

    report = verify_run(
        manifest=manifest,
        artifacts=artifacts,
        spec=spec,
        expected_size=(80.0, 40.0, 6.0),
        tolerance=1e-3,
    )
    assert report.passed is True, f"Verification failed: {report.errors}"


def test_verifier_fails_on_wrong_size_and_syntax_error() -> None:
    script_code = SAMPLE_BRACKET_PATH.read_text(encoding="utf-8")
    spec = PartSpec(
        job_id="bracket-verify-fail",
        units="mm",
        description="80x40x6 mm bracket",
        params={"length": 80.0, "width": 40.0, "thickness": 6.0, "hole_radius": 5.0},
        exports=["fcstd", "step", "stl"],
    )

    manifest, artifacts = run_freecad_job(spec=spec, script_code=script_code, prefer_mcp=True)
    bad_size_report = verify_run(
        manifest=manifest,
        artifacts=artifacts,
        spec=spec,
        expected_size=(120.0, 40.0, 6.0),
        tolerance=1e-3,
    )
    assert bad_size_report.passed is False
    assert bad_size_report.checks["expected_size_match"] is False

    bad_script = "def build(doc, spec):\n    this is a syntax error !!!\n"
    err_manifest, err_artifacts = run_freecad_job(spec=spec, script_code=bad_script, prefer_mcp=True)
    assert err_manifest.status == "error"
    err_report = verify_run(manifest=err_manifest, artifacts=err_artifacts, spec=spec)
    assert err_report.passed is False
    assert err_report.checks["runner_status_ok"] is False


def test_headless_flatpak_fallback_execution() -> None:
    script_code = SAMPLE_BRACKET_PATH.read_text(encoding="utf-8")
    spec = PartSpec(
        job_id="bracket-headless-test",
        units="mm",
        description="80x40x6 mm bracket headless fallback",
        params={"length": 80.0, "width": 40.0, "thickness": 6.0, "hole_radius": 5.0},
        exports=["fcstd", "step", "stl", "glb"],
    )

    manifest, artifacts = run_freecad_job(spec=spec, script_code=script_code, prefer_mcp=False)
    print(f"\n[HEADLESS RUN_ID] {manifest.run_id}")
    print(f"[HEADLESS MANIFEST]\n{manifest.model_dump_json(indent=2)}")

    assert manifest.backend == "flatpak_headless"
    assert manifest.status == "ok", f"Headless run failed: {manifest.stderr}"
    assert manifest.bbox is not None
    assert manifest.bbox.size == pytest.approx([80.0, 40.0, 6.0], abs=1e-3)
    assert len(artifacts) >= 4
    for ref in artifacts:
        assert len(ref.sha256) == 64
        assert ref.size_bytes > 0
        assert Path(ref.path).exists()

    report = verify_run(
        manifest=manifest,
        artifacts=artifacts,
        spec=spec,
        expected_size=(80.0, 40.0, 6.0),
        tolerance=1e-3,
    )
    assert report.passed is True, f"Headless verification failed: {report.errors}"
