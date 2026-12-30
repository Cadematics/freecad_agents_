from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from runner.schemas import PartSpec, RunManifest


def resolve_freecad_prefix(explicit: str | None, run_dir: Path, script_dir: Path) -> list[str]:
    if explicit:
        return shlex.split(explicit)

    env_cmd = os.environ.get("FREECAD_CMD")
    if env_cmd:
        return shlex.split(env_cmd)

    for candidate in ("freecadcmd", "FreeCADCmd", "freecad-cmd"):
        found = shutil.which(candidate)
        if found:
            return [found]

    if shutil.which("flatpak"):
        worker_dir = Path(__file__).resolve().parent
        return [
            "flatpak",
            "run",
            "--command=freecadcmd",
            f"--filesystem={run_dir}:rw",
            f"--filesystem={script_dir}:ro",
            f"--filesystem={worker_dir}:ro",
            "org.freecad.FreeCAD",
        ]

    raise FileNotFoundError(
        "Could not find freecadcmd/FreeCADCmd or Flatpak org.freecad.FreeCAD. "
        "Set FREECAD_CMD or pass --freecad-cmd."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run FreeCAD scripts headlessly in an isolated folder.")
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--script", required=True, type=Path)
    parser.add_argument("--runs-root", default=Path("runs"), type=Path)
    parser.add_argument("--timeout", default=120, type=int)
    parser.add_argument("--freecad-cmd", default=None, type=str)
    args = parser.parse_args()

    # Validate spec up front against the canonical schema
    spec = PartSpec.model_validate_json(args.spec.read_text(encoding="utf-8"))

    run_id = f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"
    run_dir = (args.runs_root / run_id).resolve()
    work_dir = run_dir / "work"
    out_dir = run_dir / "artifacts"
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    spec_copy = work_dir / "spec.json"
    script_copy = work_dir / "cad_script.py"
    spec_copy.write_text(spec.model_dump_json(indent=2), encoding="utf-8")
    shutil.copy2(args.script.resolve(), script_copy)

    worker_path = Path(__file__).resolve().parent / "freecad_worker.py"
    manifest_path = run_dir / "manifest.json"
    stdout_path = run_dir / "stdout.log"
    stderr_path = run_dir / "stderr.log"

    job_config_path = work_dir / "job_config.json"
    job_config_path.write_text(
        json.dumps(
            {
                "spec": str(spec_copy),
                "script": str(script_copy),
                "out_dir": str(out_dir),
                "manifest": str(manifest_path),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    bootstrap_path = work_dir / "bootstrap_worker.py"
    bootstrap_path.write_text(
        "import os, runpy\n"
        f"os.environ['FREECAD_RUNNER_CONFIG'] = {str(job_config_path)!r}\n"
        f"runpy.run_path({str(worker_path)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )

    seed = RunManifest(
        run_id=run_id,
        run_dir=str(run_dir),
        status="error",
        bbox=None,
        exported={},
        stderr="Worker did not overwrite manifest.json.",
        returncode=-1,
        timed_out=False,
    )
    manifest_path.write_text(seed.model_dump_json(indent=2), encoding="utf-8")

    freecad_prefix = resolve_freecad_prefix(
        args.freecad_cmd,
        run_dir=run_dir,
        script_dir=args.script.resolve().parent,
    )
    cmd = freecad_prefix + [str(bootstrap_path)]

    env = os.environ.copy()
    env["TMPDIR"] = str(work_dir)

    timed_out = False
    proc_rc = -1
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(work_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=args.timeout,
        )
        proc_rc = proc.returncode
        stdout_path.write_text(proc.stdout, encoding="utf-8")
        stderr_path.write_text(proc.stderr, encoding="utf-8")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout_path.write_text(exc.stdout or "", encoding="utf-8")
        stderr_path.write_text((exc.stderr or "") + f"\nTimeout after {args.timeout}s", encoding="utf-8")

    raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_manifest.setdefault("run_id", run_id)
    raw_manifest.setdefault("run_dir", str(run_dir))
    manifest = RunManifest.model_validate(raw_manifest)

    combined_stderr = stderr_path.read_text(encoding="utf-8")
    if combined_stderr.strip():
        manifest.stderr = (manifest.stderr + "\n" + combined_stderr).strip()

    manifest.run_id = run_id
    manifest.run_dir = str(run_dir)
    manifest.returncode = proc_rc
    manifest.timed_out = timed_out
    if timed_out:
        manifest.status = "timeout"

    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    print(manifest.model_dump_json(indent=2), flush=True)
    sys.exit(0 if manifest.status == "ok" else 1)


if __name__ == "__main__":
    main()
