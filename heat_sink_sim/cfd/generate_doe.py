"""Latin Hypercube Sampling (LHS) DoE generator for OpenFOAM CHT heatsink runs."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
import sys
from typing import Any

import numpy as np
from scipy.stats import qmc

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cfd.run_openfoam import run_case
from config import HeatsinkConfig

DOE_PARAM_BOUNDS: dict[str, tuple[float, float]] = {
    "fin_height_mm": (15.0, 50.0),
    "fin_spacing_mm": (1.5, 6.0),
    "fin_thickness_mm": (0.8, 3.0),
    "inlet_velocity_ms": (0.8, 5.0),
    "fan_offset_x_mm": (-25.0, 25.0),
}
DOE_PARAM_NAMES = list(DOE_PARAM_BOUNDS.keys())

DEFAULT_CSV_PATH = Path("data/cfd_dataset.csv")
DEFAULT_RUNS_DIR = Path("cfd/runs/doe")

CSV_COLUMNS = [
    "sample_id",
    *HeatsinkConfig.model_fields.keys(),
    "R_th_C_W",
    "dP_Pa",
    "T_max_K",
    "converged",
    "runtime_s",
]


def sample_lhs_configs(
    n_samples: int,
    seed: int = 42,
) -> list[tuple[int, HeatsinkConfig]]:
    """Sample N valid HeatsinkConfig instances using Latin Hypercube Sampling."""
    if n_samples <= 0:
        raise ValueError(f"n_samples must be positive, got {n_samples}")

    lower = np.array([DOE_PARAM_BOUNDS[k][0] for k in DOE_PARAM_NAMES], dtype=float)
    upper = np.array([DOE_PARAM_BOUNDS[k][1] for k in DOE_PARAM_NAMES], dtype=float)

    configs: list[tuple[int, HeatsinkConfig]] = []
    attempt_seed = seed
    batch_size = n_samples

    while len(configs) < n_samples:
        sampler = qmc.LatinHypercube(d=len(DOE_PARAM_NAMES), seed=attempt_seed)
        unit_samples = sampler.random(n=batch_size)
        scaled = qmc.scale(unit_samples, lower, upper)

        for row in scaled:
            params = {name: round(float(val), 4) for name, val in zip(DOE_PARAM_NAMES, row)}
            try:
                cfg = HeatsinkConfig(**params)
            except Exception:
                continue
            configs.append((len(configs), cfg))
            if len(configs) == n_samples:
                break

        attempt_seed += 1

    return configs


def _load_completed_ids(csv_path: Path) -> set[int]:
    """Read already-completed sample_id values from an existing dataset CSV."""
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return set()

    completed: set[int] = set()
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw_id = row.get("sample_id")
            if raw_id is not None and raw_id.strip() != "":
                completed.add(int(raw_id))
    return completed


def _append_row(csv_path: Path, row: dict[str, Any]) -> None:
    """Append a single completed result row to CSV immediately and flush to disk."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not csv_path.exists() or csv_path.stat().st_size == 0

    with csv_path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        if write_header:
            writer.writeheader()
        writer.writerow(row)
        f.flush()


def generate_doe(
    n_samples: int = 20,
    *,
    csv_path: Path = DEFAULT_CSV_PATH,
    runs_dir: Path = DEFAULT_RUNS_DIR,
    seed: int = 42,
    resume: bool = False,
    timeout_s: int = 300,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Generate LHS samples and run each OpenFOAM CHT case sequentially."""
    samples = sample_lhs_configs(n_samples=n_samples, seed=seed)

    if dry_run:
        print(f"Dry run: generated {len(samples)} valid HeatsinkConfig LHS samples (seed={seed}):")
        for sample_id, cfg in samples:
            print(
                f"  [{sample_id:03d}] H_f={cfg.fin_height_mm:5.2f} s={cfg.fin_spacing_mm:4.2f} "
                f"t_f={cfg.fin_thickness_mm:4.2f} U_in={cfg.inlet_velocity_ms:4.2f} "
                f"off_x={cfg.fan_offset_x_mm:+6.2f} (fins={cfg.num_fins})"
            )
        return []

    completed_ids: set[int] = set()
    if resume:
        completed_ids = _load_completed_ids(csv_path)
        if completed_ids:
            print(f"Resuming: found {len(completed_ids)} completed samples in {csv_path}.")
    elif csv_path.exists():
        csv_path.unlink()

    results: list[dict[str, Any]] = []
    runs_dir.mkdir(parents=True, exist_ok=True)

    for sample_id, cfg in samples:
        if sample_id in completed_ids:
            print(f"[{sample_id + 1}/{n_samples}] sample_id={sample_id} already completed — skipping.")
            continue

        run_dir = runs_dir / f"sample_{sample_id:03d}"
        print(
            f"[{sample_id + 1}/{n_samples}] Running sample_id={sample_id} -> {run_dir} | "
            f"H_f={cfg.fin_height_mm:.2f}, s={cfg.fin_spacing_mm:.2f}, "
            f"t_f={cfg.fin_thickness_mm:.2f}, U_in={cfg.inlet_velocity_ms:.2f}, "
            f"off_x={cfg.fan_offset_x_mm:+.2f}"
        )

        kpis = run_case(cfg, run_dir, timeout_s=timeout_s)
        row = {"sample_id": sample_id, **kpis}
        _append_row(csv_path, row)
        results.append(row)

        print(
            f"    -> converged={row['converged']} | T_max={row['T_max_K']} K | "
            f"R_th={row['R_th_C_W']} C/W | dP={row['dP_Pa']} Pa | "
            f"runtime={row['runtime_s']} s"
        )

    print(f"DoE complete. Dataset saved to {csv_path}.")
    return results


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate LHS DoE samples and run OpenFOAM CHT simulations sequentially."
    )
    parser.add_argument(
        "--n-samples",
        type=int,
        default=20,
        help="Number of Latin Hypercube samples to generate and simulate (default: 20).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip sample_ids already present in the output CSV and append remaining runs.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducible Latin Hypercube sampling (default: 42).",
    )
    parser.add_argument(
        "--out-csv",
        type=Path,
        default=DEFAULT_CSV_PATH,
        help=f"Output CSV dataset path (default: {DEFAULT_CSV_PATH}).",
    )
    parser.add_argument(
        "--runs-dir",
        type=Path,
        default=DEFAULT_RUNS_DIR,
        help=f"Directory for individual OpenFOAM run folders (default: {DEFAULT_RUNS_DIR}).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Per-simulation timeout in seconds (default: 300).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and validate LHS samples without executing OpenFOAM.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    generate_doe(
        n_samples=args.n_samples,
        csv_path=args.out_csv,
        runs_dir=args.runs_dir,
        seed=args.seed,
        resume=args.resume,
        timeout_s=args.timeout,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
