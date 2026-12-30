"""Isolated Flatpak headless fallback runner using `freecadcmd`."""

from __future__ import annotations

import json
import subprocess
import textwrap
from pathlib import Path
from typing import Any

from backend.core.config import settings
from backend.core.schemas import BoundingBox, PartSpec, RunManifest

BOOTSTRAP_WORKER_TEMPLATE = textwrap.dedent(
    """\
    import importlib.util
    import json
    import os
    import sys
    import traceback
    from pathlib import Path

    CONFIG_PATH = Path({config_path!r})


    def _compute_combined_bbox(objs):
        xmin = ymin = zmin = float("inf")
        xmax = ymax = zmax = float("-inf")
        total_vol = 0.0
        total_area = 0.0
        shape_count = 0
        for obj in objs:
            if hasattr(obj, "Shape") and obj.Shape and not obj.Shape.isNull():
                bb = obj.Shape.BoundBox
                if bb.XLength > 0 or bb.YLength > 0 or bb.ZLength > 0:
                    xmin = min(xmin, float(bb.XMin))
                    ymin = min(ymin, float(bb.YMin))
                    zmin = min(zmin, float(bb.ZMin))
                    xmax = max(xmax, float(bb.XMax))
                    ymax = max(ymax, float(bb.YMax))
                    zmax = max(zmax, float(bb.ZMax))
                    shape_count += 1
                    try:
                        total_vol += float(obj.Shape.Volume)
                    except Exception:
                        pass
                    try:
                        total_area += float(obj.Shape.Area)
                    except Exception:
                        pass
        if shape_count == 0:
            return None, {{"shape_count": 0, "volume_mm3": 0.0, "area_mm2": 0.0}}
        bbox = {{
            "min": [xmin, ymin, zmin],
            "max": [xmax, ymax, zmax],
            "size": [xmax - xmin, ymax - ymin, zmax - zmin],
        }}
        metrics = {{
            "shape_count": shape_count,
            "volume_mm3": total_vol,
            "area_mm2": total_area,
        }}
        return bbox, metrics


    def main():
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        run_id = cfg["run_id"]
        script_path = Path(cfg["script_path"])
        artifacts_dir = Path(cfg["artifacts_dir"])
        result_path = Path(cfg["result_path"])
        spec = cfg["spec"]
        exports = [str(e).lower().lstrip(".") for e in spec.get("exports", [])]

        artifacts_dir.mkdir(parents=True, exist_ok=True)
        result = {{
            "status": "error",
            "bbox": None,
            "exported": {{}},
            "metrics": {{}},
            "stderr": "",
        }}

        doc = None
        try:
            import FreeCAD
            import Mesh
            import Part

            doc_name = f"Job_{{run_id[:16]}}"
            if doc_name in FreeCAD.listDocuments():
                FreeCAD.closeDocument(doc_name)
            doc = FreeCAD.newDocument(doc_name)

            mod_spec = importlib.util.spec_from_file_location("user_cad_script", str(script_path))
            if mod_spec is None or mod_spec.loader is None:
                raise RuntimeError(f"Could not load script from {{script_path}}")
            module = importlib.util.module_from_spec(mod_spec)
            mod_spec.loader.exec_module(module)

            built_obj = None
            if hasattr(module, "build") and callable(module.build):
                built_obj = module.build(doc, spec)

            doc.recompute()

            if built_obj is not None and hasattr(built_obj, "Shape") and not built_obj.Shape.isNull():
                export_objs = [built_obj]
            else:
                export_objs = [
                    o for o in doc.Objects
                    if hasattr(o, "Shape") and o.Shape and not o.Shape.isNull()
                ]

            bbox, metrics = _compute_combined_bbox(export_objs)
            metrics["freecad_version"] = ".".join(str(x) for x in FreeCAD.Version()[:3])
            metrics["object_count"] = len(doc.Objects)

            exported = {{}}
            stem = cfg.get("artifact_stem", "model")

            # Always ensure STL is generated if GLB is requested so host can convert STL->GLB.
            export_queue = list(dict.fromkeys(exports))
            if "glb" in export_queue and "stl" not in export_queue:
                export_queue.append("stl")

            for fmt in export_queue:
                if fmt == "fcstd":
                    out_file = artifacts_dir / f"{{stem}}.FCStd"
                    doc.saveAs(str(out_file))
                    exported["fcstd"] = str(out_file)
                elif fmt in ("step", "stp"):
                    out_file = artifacts_dir / f"{{stem}}.step"
                    if export_objs:
                        Part.export(export_objs, str(out_file))
                        exported["step"] = str(out_file)
                elif fmt == "stl":
                    out_file = artifacts_dir / f"{{stem}}.stl"
                    if export_objs:
                        Mesh.export(export_objs, str(out_file))
                        exported["stl"] = str(out_file)
                elif fmt in ("iges", "igs"):
                    out_file = artifacts_dir / f"{{stem}}.iges"
                    if export_objs:
                        Part.export(export_objs, str(out_file))
                        exported["iges"] = str(out_file)
                elif fmt == "obj":
                    out_file = artifacts_dir / f"{{stem}}.obj"
                    if export_objs:
                        Mesh.export(export_objs, str(out_file))
                        exported["obj"] = str(out_file)

            result = {{
                "status": "ok",
                "bbox": bbox,
                "exported": exported,
                "metrics": metrics,
                "stderr": "",
            }}
        except Exception:
            result["status"] = "error"
            result["stderr"] = traceback.format_exc()
        finally:
            try:
                if doc is not None:
                    import FreeCAD

                    if doc.Name in FreeCAD.listDocuments():
                        FreeCAD.closeDocument(doc.Name)
            except Exception:
                pass
            result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")


    main()
    """
)


def prepare_job_workspace(
    run_id: str,
    run_dir: Path,
    spec: PartSpec,
    script_code: str,
    artifact_stem: str = "model",
) -> dict[str, Path]:
    """Create isolated work/ and artifacts/ directories with script, config, and bootstrap worker."""
    run_dir = run_dir.resolve()
    work_dir = run_dir / "work"
    artifacts_dir = run_dir / "artifacts"
    work_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    script_path = work_dir / "script.py"
    script_path.write_text(script_code, encoding="utf-8")

    result_path = work_dir / "worker_result.json"
    config_path = work_dir / "job_config.json"
    job_config: dict[str, Any] = {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "script_path": str(script_path),
        "artifacts_dir": str(artifacts_dir),
        "result_path": str(result_path),
        "artifact_stem": artifact_stem,
        "spec": spec.model_dump(mode="json"),
    }
    config_path.write_text(json.dumps(job_config, indent=2), encoding="utf-8")

    bootstrap_path = work_dir / "bootstrap_worker.py"
    bootstrap_source = BOOTSTRAP_WORKER_TEMPLATE.format(config_path=str(config_path))
    bootstrap_path.write_text(bootstrap_source, encoding="utf-8")

    return {
        "run_dir": run_dir,
        "work_dir": work_dir,
        "artifacts_dir": artifacts_dir,
        "script_path": script_path,
        "config_path": config_path,
        "bootstrap_path": bootstrap_path,
        "result_path": result_path,
    }


def run_headless_job(
    run_id: str,
    run_dir: Path,
    spec: PartSpec,
    script_code: str,
    timeout_s: int | None = None,
    flatpak_app_id: str | None = None,
    artifact_stem: str = "model",
) -> RunManifest:
    """Execute a FreeCAD script via headless Flatpak `freecadcmd` and emit a validated RunManifest."""
    paths = prepare_job_workspace(
        run_id=run_id,
        run_dir=run_dir,
        spec=spec,
        script_code=script_code,
        artifact_stem=artifact_stem,
    )
    timeout = int(timeout_s if timeout_s is not None else settings.FREECAD_MCP_TIMEOUT_S)
    app_id = flatpak_app_id or settings.FREECAD_FLATPAK_APP_ID

    cmd = [
        "flatpak",
        "run",
        "--command=freecadcmd",
        app_id,
        str(paths["bootstrap_path"]),
    ]

    timed_out = False
    returncode = 0
    proc_stderr = ""
    proc_stdout = ""

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        returncode = proc.returncode
        proc_stdout = proc.stdout or ""
        proc_stderr = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = -1
        proc_stderr = f"Headless FreeCAD job timed out after {timeout}s.\n{exc.stderr or ''}".strip()
    except FileNotFoundError as exc:
        returncode = 127
        proc_stderr = f"Flatpak executable not found: {exc}"
    except Exception as exc:  # pragma: no cover - defensive
        returncode = 1
        proc_stderr = f"Unexpected headless execution error: {exc}"

    worker_data: dict[str, Any] = {}
    if paths["result_path"].exists():
        try:
            worker_data = json.loads(paths["result_path"].read_text(encoding="utf-8"))
        except Exception as exc:
            proc_stderr = f"{proc_stderr}\nFailed to parse worker_result.json: {exc}".strip()

    worker_stderr = str(worker_data.get("stderr", "") or "")
    combined_stderr = "\n".join(part for part in (worker_stderr, proc_stderr) if part.strip())

    bbox_raw = worker_data.get("bbox")
    bbox = BoundingBox.model_validate(bbox_raw) if isinstance(bbox_raw, dict) else None

    if timed_out:
        status = "timeout"
    elif worker_data.get("status") == "ok" and returncode == 0:
        status = "ok"
    else:
        status = "error"
        if not combined_stderr and proc_stdout:
            combined_stderr = proc_stdout[-2000:]

    return RunManifest(
        run_id=run_id,
        run_dir=str(paths["run_dir"]),
        status=status,
        backend="flatpak_headless",
        bbox=bbox,
        exported=dict(worker_data.get("exported", {})),
        metrics=dict(worker_data.get("metrics", {})),
        stderr=combined_stderr,
        returncode=returncode,
        timed_out=timed_out,
    )
