import argparse
import json
import os
import sys
import traceback
from pathlib import Path

import FreeCAD as App


def compute_bbox(shapes):
    if not shapes:
        return None
    bbox = shapes[0].BoundBox
    for s in shapes[1:]:
        bbox.add(s.BoundBox)
    return {
        "min": [bbox.XMin, bbox.YMin, bbox.ZMin],
        "max": [bbox.XMax, bbox.YMax, bbox.ZMax],
        "size": [bbox.XLength, bbox.YLength, bbox.ZLength],
    }


def export_artifacts(doc, objects, exports, out_dir: Path):
    exported = {}
    fmt_set = {e.lower() for e in exports}

    if "fcstd" in fmt_set:
        fc_path = out_dir / "model.FCStd"
        doc.saveAs(str(fc_path))
        exported["fcstd"] = str(fc_path)

    shapes = [o.Shape for o in objects if hasattr(o, "Shape") and not o.Shape.isNull()]
    if not shapes:
        return exported

    if len(shapes) == 1:
        compound_shape = shapes[0]
    else:
        compound = doc.addObject("Part::Compound", "ExportCompound")
        compound.Links = objects
        doc.recompute()
        compound_shape = compound.Shape

    if "step" in fmt_set:
        step_path = out_dir / "model.step"
        compound_shape.exportStep(str(step_path))
        exported["step"] = str(step_path)

    if "stl" in fmt_set:
        stl_path = out_dir / "model.stl"
        compound_shape.exportStl(str(stl_path))
        exported["stl"] = str(stl_path)

    return exported


def load_job_paths():
    cfg_env = os.environ.get("FREECAD_RUNNER_CONFIG")
    if cfg_env:
        cfg = json.loads(Path(cfg_env).read_text(encoding="utf-8"))
        return (
            Path(cfg["spec"]),
            Path(cfg["script"]),
            Path(cfg["out_dir"]),
            Path(cfg["manifest"]),
        )

    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--script", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    return args.spec, args.script, args.out_dir, args.manifest


def main():
    spec_path, script_path, out_dir, manifest_path = load_job_paths()
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "status": "error",
        "bbox": None,
        "exported": {},
        "stderr": "",
    }

    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        doc = App.newDocument("RunnerDoc")

        ns = {"__name__": "user_cad_script", "__file__": str(script_path)}
        code = script_path.read_text(encoding="utf-8")
        exec(compile(code, str(script_path), "exec"), ns)

        if "build" not in ns or not callable(ns["build"]):
            raise RuntimeError("CAD script must define a callable build(doc, spec) function.")

        objs = ns["build"](doc, spec) or []
        shapes = [o.Shape for o in objs if hasattr(o, "Shape") and not o.Shape.isNull()]
        manifest["bbox"] = compute_bbox(shapes)

        exports = spec.get("exports", ["fcstd"])
        manifest["exported"] = export_artifacts(doc, objs, exports, out_dir)
        manifest["status"] = "ok"
    except Exception:
        manifest["stderr"] = traceback.format_exc()
        manifest["status"] = "error"

    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    sys.exit(0 if manifest["status"] == "ok" else 1)


if __name__ == "__main__":
    main()
