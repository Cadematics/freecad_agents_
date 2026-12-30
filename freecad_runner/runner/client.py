from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from runner.schemas import ArtifactRef, PartSpec, RunManifest


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_last_json_object(text: str) -> dict[str, object]:
    decoder = json.JSONDecoder()
    last_obj: dict[str, object] = {}
    idx = 0
    while idx < len(text):
        brace = text.find("{", idx)
        if brace == -1:
            break
        try:
            obj, end = decoder.raw_decode(text, brace)
            if isinstance(obj, dict) and "run_dir" in obj:
                last_obj = obj
            idx = end
        except json.JSONDecodeError:
            idx = brace + 1
    return last_obj


def run_freecad_job(
    spec: PartSpec,
    script_path: Path,
    runs_root: Path = Path("runs"),
    timeout: int = 120,
    freecad_cmd: str | None = None,
) -> tuple[RunManifest, list[ArtifactRef]]:
    runs_root.mkdir(parents=True, exist_ok=True)
    spec_file = runs_root / f".spec_{spec.job_id}.json"
    spec_file.write_text(spec.model_dump_json(indent=2), encoding="utf-8")

    cli_path = Path(__file__).resolve().parent / "cli.py"
    cmd = [
        sys.executable,
        str(cli_path),
        "--spec",
        str(spec_file),
        "--script",
        str(script_path.resolve()),
        "--runs-root",
        str(runs_root.resolve()),
        "--timeout",
        str(timeout),
    ]
    if freecad_cmd:
        cmd.extend(["--freecad-cmd", freecad_cmd])

    proc = subprocess.run(cmd, capture_output=True, text=True)
    spec_file.unlink(missing_ok=True)

    data = _extract_last_json_object(proc.stdout)
    run_dir_val = data.get("run_dir")
    manifest_path = Path(str(run_dir_val)) / "manifest.json" if run_dir_val else None

    if manifest_path and manifest_path.exists():
        manifest = RunManifest.from_file(manifest_path)
    else:
        manifest = RunManifest(
            run_id="unknown",
            run_dir=str(runs_root.resolve()),
            status="error",
            stderr=proc.stderr or proc.stdout,
            returncode=proc.returncode,
        )

    artifacts: list[ArtifactRef] = []
    for kind, p in manifest.exported.items():
        fp = Path(p)
        if fp.exists():
            artifacts.append(
                ArtifactRef(
                    kind=kind,
                    path=str(fp),
                    run_id=manifest.run_id,
                )
            )
    return manifest, artifacts


def verify_manifest(
    manifest: RunManifest,
    expected_size: list[float] | None = None,
    tol: float = 1e-3,
) -> list[str]:
    errors: list[str] = []
    if manifest.status != "ok":
        errors.append(f"Runner status is {manifest.status}: {manifest.stderr.strip()}")
        return errors
    if manifest.bbox is None or any(d <= 0 for d in manifest.bbox.size):
        errors.append("Invalid or empty bounding box.")
    if not manifest.exported:
        errors.append("No artifacts were exported.")
    if expected_size is not None and manifest.bbox is not None:
        for actual, target, axis in zip(manifest.bbox.size, expected_size, ("X", "Y", "Z")):
            if abs(actual - target) > tol:
                errors.append(f"BBox {axis} size {actual} != expected {target} (tol={tol}).")
    return errors
