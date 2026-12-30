"""Phase 07 tests for the AST safety guard in executor.py."""

from __future__ import annotations

from pathlib import Path

from backend.core.schemas import PartSpec
from backend.mcp_bridge.executor import run_freecad_job, validate_script_safety


def test_ast_guard_blocks_destructive_and_subprocess_calls() -> None:
    bad_rmtree = "import shutil\ndef build(doc, spec):\n    shutil.rmtree('/')\n"
    violations_1 = validate_script_safety(bad_rmtree)
    assert violations_1
    assert any("rmtree" in v for v in violations_1)

    bad_subproc = "import subprocess\ndef build(doc, spec):\n    subprocess.run(['ls'])\n"
    violations_2 = validate_script_safety(bad_subproc)
    assert violations_2
    assert any("subprocess" in v for v in violations_2)

    bad_eval = "def build(doc, spec):\n    eval('1+1')\n"
    violations_3 = validate_script_safety(bad_eval)
    assert violations_3
    assert any("eval" in v for v in violations_3)

    spec = PartSpec(description="Malicious test", params={"length": 10, "width": 10, "thickness": 5})
    manifest, artifacts = run_freecad_job(spec=spec, script_code=bad_rmtree, prefer_mcp=True, runs_root=Path("runs"))
    assert manifest.status == "error"
    assert manifest.metrics.get("safety_blocked") is True
    assert "Security AST guard blocked" in manifest.stderr
    assert artifacts == []


def test_ast_guard_allows_clean_freecad_script() -> None:
    safe_script = Path("examples/sample_bracket.py").read_text(encoding="utf-8")
    assert validate_script_safety(safe_script) == []
