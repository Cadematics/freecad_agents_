"""OpenFOAM v2606 CHT simulation runner and KPI parser for heatsink designs."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad.build_case import build_case
from config import HeatsinkConfig

BASE_CASE_DIR = PROJECT_ROOT / "cfd" / "base_case"
_FLOAT_RE = r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"


def _inject_boundary_conditions(run_dir: Path, config: HeatsinkConfig) -> None:
    """Inject inlet velocity, ambient temperature, heat power, and domain bounds."""
    # 1. 0/air/U -> fan_inlet velocity along +Y
    u_path = run_dir / "0" / "air" / "U"
    u_text = u_path.read_text(encoding="utf-8")
    u_updated, count = re.subn(
        r"(fan_inlet\s*\{[^}]*?value\s+uniform\s+)\([^)]+\)(\s*;)",
        rf"\g<1>(0 {config.inlet_velocity_ms:.6g} 0)\g<2>",
        u_text,
        count=1,
        flags=re.DOTALL,
    )
    if count != 1:
        raise RuntimeError(f"Failed to inject inlet_velocity_ms into {u_path}")
    u_path.write_text(u_updated, encoding="utf-8")

    # 2. 0/air/T -> ambient_temp_k (internalField, fan_inlet, outlet inletValue/value)
    t_air_path = run_dir / "0" / "air" / "T"
    t_air_text = t_air_path.read_text(encoding="utf-8")
    t_air_updated = re.sub(
        r"((?:internalField|inletValue|value)\s+uniform\s+)[^;]+(;)",
        rf"\g<1>{config.ambient_temp_k:.6g}\g<2>",
        t_air_text,
    )
    t_air_path.write_text(t_air_updated, encoding="utf-8")

    # 3. 0/heatsink/T -> ambient_temp_k (internalField) and heat_power_w (Q)
    t_hs_path = run_dir / "0" / "heatsink" / "T"
    t_hs_text = t_hs_path.read_text(encoding="utf-8")
    t_hs_updated = re.sub(
        r"(internalField\s+uniform\s+)[^;]+(;)",
        rf"\g<1>{config.ambient_temp_k:.6g}\g<2>",
        t_hs_text,
        count=1,
    )
    t_hs_updated, q_count = re.subn(
        r"(Q\s+uniform\s+)[^;]+(;)",
        rf"\g<1>{config.heat_power_w:.6g}\g<2>",
        t_hs_updated,
        count=1,
    )
    if q_count != 1:
        raise RuntimeError(f"Failed to inject heat_power_w into {t_hs_path}")
    t_hs_path.write_text(t_hs_updated, encoding="utf-8")

    # 4. system/blockMeshDict -> enclosure bounds in meters
    bm_path = run_dir / "system" / "blockMeshDict"
    if bm_path.exists():
        x_half = config.enc_wid_mm / 2000.0
        y_half = config.enc_len_mm / 2000.0
        z_top = config.enc_height_mm / 1000.0
        vertices_block = (
            "vertices\n(\n"
            f"    ({-x_half:.6f} {-y_half:.6f}  0.000000) // 0\n"
            f"    ({ x_half:.6f} {-y_half:.6f}  0.000000) // 1\n"
            f"    ({ x_half:.6f} { y_half:.6f}  0.000000) // 2\n"
            f"    ({-x_half:.6f} { y_half:.6f}  0.000000) // 3\n"
            f"    ({-x_half:.6f} {-y_half:.6f}  {z_top:.6f}) // 4\n"
            f"    ({ x_half:.6f} {-y_half:.6f}  {z_top:.6f}) // 5\n"
            f"    ({ x_half:.6f} { y_half:.6f}  {z_top:.6f}) // 6\n"
            f"    ({-x_half:.6f} { y_half:.6f}  {z_top:.6f}) // 7\n"
            ");"
        )
        bm_text = bm_path.read_text(encoding="utf-8")
        bm_updated = re.sub(r"vertices\s*\(.*?\);", vertices_block, bm_text, count=1, flags=re.DOTALL)
        bm_path.write_text(bm_updated, encoding="utf-8")

    # 5. system/snappyHexMeshDict -> locationsInMesh guaranteed inside air & heatsink
    shm_path = run_dir / "system" / "snappyHexMeshDict"
    if shm_path.exists():
        plenum_y = -(config.base_len_mm / 2.0 + max(2.0, (config.enc_len_mm - config.base_len_mm) / 4.0)) / 1000.0
        plenum_y = max(plenum_y, -(config.enc_len_mm / 2.0 - 4.0) / 1000.0)
        air_z = config.enc_height_mm / 2000.0
        hs_z = config.base_thick_mm / 2000.0
        loc_block = (
            "locationsInMesh\n    (\n"
            f"        ((0.0 {plenum_y:.6f} {air_z:.6f}) air)\n"
            f"        ((0.0 0.000000 {hs_z:.6f}) heatsink)\n"
            "    );"
        )
        shm_text = shm_path.read_text(encoding="utf-8")
        shm_updated = re.sub(
            r"locationsInMesh\s*\(.*?\);",
            loc_block,
            shm_text,
            count=1,
            flags=re.DOTALL,
        )
        shm_path.write_text(shm_updated, encoding="utf-8")


def parse_solver_log(log_path: Path, config: HeatsinkConfig) -> dict[str, Any]:
    """Parse KPIs and convergence status from logs/log.chtMultiRegionSimpleFoam."""
    if not log_path.exists():
        return {
            "T_max_K": None,
            "dP_Pa": None,
            "R_th_C_W": None,
            "converged": False,
        }

    text = log_path.read_text(encoding="utf-8", errors="replace")

    t_max_matches = re.findall(rf"max\(heatsink_solid\)\s+of\s+T\s*=\s*({_FLOAT_RE})", text)
    p_in_matches = re.findall(rf"areaAverage\(fan_inlet\)\s+of\s+p_rgh\s*=\s*({_FLOAT_RE})", text)
    p_out_matches = re.findall(rf"areaAverage\(outlet\)\s+of\s+p_rgh\s*=\s*({_FLOAT_RE})", text)

    t_max_k = float(t_max_matches[-1]) if t_max_matches else None
    p_in = float(p_in_matches[-1]) if p_in_matches else None
    p_out = float(p_out_matches[-1]) if p_out_matches else None

    dp_pa = round(p_in - p_out, 6) if (p_in is not None and p_out is not None) else None
    r_th = (
        round((t_max_k - config.ambient_temp_k) / config.heat_power_w, 6)
        if t_max_k is not None
        else None
    )

    has_fatal = "FOAM FATAL" in text
    completed = bool(re.search(r"^\s*End\s*$", text, flags=re.MULTILINE))

    # Verify final-iteration residuals did not diverge
    residual_matches = re.findall(
        rf"Solving for (?:Ux|Uy|Uz|h|p_rgh),\s+Initial residual\s*=\s*({_FLOAT_RE})",
        text,
    )
    residuals_ok = True
    if residual_matches:
        last_residuals = [float(r) for r in residual_matches[-6:]]
        residuals_ok = all(math.isfinite(r) and r < 1e-1 for r in last_residuals)
    else:
        residuals_ok = False

    kpis_valid = (
        t_max_k is not None
        and dp_pa is not None
        and r_th is not None
        and math.isfinite(t_max_k)
        and math.isfinite(dp_pa)
        and math.isfinite(r_th)
        and config.ambient_temp_k < t_max_k < 2000.0
    )

    converged = completed and not has_fatal and kpis_valid and residuals_ok

    return {
        "T_max_K": t_max_k,
        "dP_Pa": dp_pa,
        "R_th_C_W": r_th,
        "converged": converged,
    }


def run_case(
    config: HeatsinkConfig,
    run_dir: Path | str,
    timeout_s: int = 300,
) -> dict[str, Any]:
    """Generate CAD, set up OpenFOAM case, execute run.sh, and return parsed KPIs."""
    run_path = Path(run_dir)
    t_start = time.perf_counter()

    # Prepare clean run directory from base_case
    if run_path.exists():
        shutil.rmtree(run_path)
    run_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(BASE_CASE_DIR, run_path)

    # Generate parametric STLs into run_dir/constant/triSurface/
    tri_dir = run_path / "constant" / "triSurface"
    build_case(config, tri_dir, verbose=False)

    # Inject boundary conditions and domain sizing from HeatsinkConfig
    _inject_boundary_conditions(run_path, config)

    # Run OpenFOAM pipeline (run.sh handles mm->m STL conversion, meshing, splitting, solving)
    timed_out = False
    returncode = -1
    try:
        proc = subprocess.run(
            ["bash", "run.sh"],
            cwd=run_path,
            timeout=timeout_s,
            capture_output=True,
            text=True,
            check=False,
        )
        returncode = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True

    runtime_s = round(time.perf_counter() - t_start, 3)

    parsed = parse_solver_log(run_path / "logs" / "log.chtMultiRegionSimpleFoam", config)
    converged = bool(parsed["converged"]) and (returncode == 0) and (not timed_out)

    result: dict[str, Any] = config.model_dump()
    result.update(
        {
            "R_th_C_W": parsed["R_th_C_W"],
            "dP_Pa": parsed["dP_Pa"],
            "T_max_K": parsed["T_max_K"],
            "converged": converged,
            "runtime_s": runtime_s,
        }
    )
    return result


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a parametric OpenFOAM v2606 CHT heatsink simulation."
    )
    parser.add_argument(
        "--test-single",
        action="store_true",
        help="Run a single baseline HeatsinkConfig into cfd/runs/test_single and print KPI JSON.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output run directory (default: cfd/runs/test_single when --test-single is set).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Subprocess timeout in seconds (default: 300).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional JSON file matching HeatsinkConfig fields.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)

    if args.config is not None:
        cfg = HeatsinkConfig(**json.loads(args.config.read_text(encoding="utf-8")))
    else:
        cfg = HeatsinkConfig()

    if args.out is not None:
        run_dir = args.out
    elif args.test_single:
        run_dir = Path("cfd/runs/test_single")
    else:
        raise SystemExit("Provide --test-single or --out <run_dir>.")

    kpis = run_case(cfg, run_dir, timeout_s=args.timeout)
    print(json.dumps(kpis, indent=2))


if __name__ == "__main__":
    main()
