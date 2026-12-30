"""Surrogate-guided multi-objective heatsink optimizer with optional OpenFOAM verification."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any

import numpy as np
from pydantic import ValidationError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import HeatsinkConfig
from surrogate.predict import DEFAULT_ARTIFACTS_DIR, load_artifacts, predict_batch

DEFAULT_VERIFY_DIR = PROJECT_ROOT / "cfd" / "runs" / "verify_best"


@dataclass(frozen=True)
class OptimizationCandidate:
    """Single ranked candidate design with surrogate predictions and weighted score."""

    rank: int
    config: HeatsinkConfig
    score: float
    rth_mean: float
    rth_lower_2sigma: float
    rth_upper_2sigma: float
    dp_mean: float
    dp_lower_2sigma: float
    dp_upper_2sigma: float


@dataclass(frozen=True)
class OptimizationResult:
    """Output of a surrogate optimization run."""

    candidates: list[OptimizationCandidate]
    n_evaluated: int
    thermal_weight: float
    locked_params: dict[str, float]
    transforms: dict[str, str]
    verification: dict[str, Any] | None = None


def _validate_locked_params(
    bounds: dict[str, list[float]],
    lock_fan_offset: float | None,
    lock_velocity: float | None,
) -> dict[str, float]:
    """Validate optional locked constraint values against HeatsinkConfig and artifact bounds."""
    locked: dict[str, float] = {}
    if lock_fan_offset is not None:
        lo, hi = bounds["fan_offset_x_mm"]
        if not (lo <= lock_fan_offset <= hi):
            raise ValueError(
                f"--lock-fan-offset={lock_fan_offset} is outside allowed bounds [{lo}, {hi}] mm."
            )
        locked["fan_offset_x_mm"] = float(lock_fan_offset)

    if lock_velocity is not None:
        lo, hi = bounds["inlet_velocity_ms"]
        if not (lo <= lock_velocity <= hi):
            raise ValueError(
                f"--lock-velocity={lock_velocity} is outside allowed bounds [{lo}, {hi}] m/s."
            )
        locked["inlet_velocity_ms"] = float(lock_velocity)

    # Confirm locked values satisfy HeatsinkConfig defaults/validators
    if locked:
        HeatsinkConfig(**locked)
    return locked


def sample_valid_configs(
    n_candidates: int,
    feature_names: list[str],
    bounds: dict[str, list[float]],
    *,
    locked_params: dict[str, float] | None = None,
    seed: int = 42,
) -> tuple[list[HeatsinkConfig], np.ndarray]:
    """Sample `n_candidates` valid HeatsinkConfig instances within design bounds."""
    if n_candidates <= 0:
        raise ValueError(f"n_candidates must be positive, got {n_candidates}.")

    locked = dict(locked_params or {})
    rng = np.random.default_rng(seed)

    lower = np.array([bounds[name][0] for name in feature_names], dtype=float)
    upper = np.array([bounds[name][1] for name in feature_names], dtype=float)

    configs: list[HeatsinkConfig] = []
    feature_rows: list[list[float]] = []

    max_batches = 50
    for _ in range(max_batches):
        remaining = n_candidates - len(configs)
        if remaining <= 0:
            break

        raw = rng.uniform(lower, upper, size=(remaining, len(feature_names)))
        for row_idx in range(remaining):
            params: dict[str, float] = {}
            for col_idx, name in enumerate(feature_names):
                if name in locked:
                    params[name] = locked[name]
                else:
                    params[name] = round(float(raw[row_idx, col_idx]), 4)
            try:
                cfg = HeatsinkConfig(**params)
            except ValidationError:
                continue

            configs.append(cfg)
            feature_rows.append([float(getattr(cfg, name)) for name in feature_names])
            if len(configs) == n_candidates:
                break

    if len(configs) < n_candidates:
        raise RuntimeError(
            f"Only generated {len(configs)}/{n_candidates} valid HeatsinkConfig candidates "
            f"with locked constraints {locked}."
        )

    return configs, np.asarray(feature_rows, dtype=float)


def optimize_designs(
    *,
    n_candidates: int = 5000,
    top_k: int = 5,
    thermal_weight: float = 0.6,
    lock_fan_offset: float | None = None,
    lock_velocity: float | None = None,
    seed: int = 42,
    artifacts_dir: Path | str | None = None,
    verify: bool = False,
    verify_dir: Path = DEFAULT_VERIFY_DIR,
    timeout_s: int = 300,
) -> OptimizationResult:
    """Sample valid candidates, rank via GP surrogates, and optionally verify #1 in OpenFOAM."""
    if not (0.0 <= thermal_weight <= 1.0):
        raise ValueError(f"thermal_weight must be in [0.0, 1.0], got {thermal_weight}.")
    if top_k <= 0:
        raise ValueError(f"top_k must be positive, got {top_k}.")

    bundle = load_artifacts(artifacts_dir)
    metadata = bundle.metadata
    feature_names: list[str] = list(metadata["feature_names"])
    bounds: dict[str, list[float]] = metadata["bounds"]
    transforms: dict[str, str] = dict(metadata["transforms"])

    locked = _validate_locked_params(bounds, lock_fan_offset, lock_velocity)

    configs, X = sample_valid_configs(
        n_candidates=n_candidates,
        feature_names=feature_names,
        bounds=bounds,
        locked_params=locked,
        seed=seed,
    )

    preds = predict_batch(X, artifacts_dir=artifacts_dir)
    rth = preds["R_th_C_W"]
    dp = preds["dP_Pa"]

    rth_mean = rth["mean"]
    dp_mean = dp["mean"]

    rth_span = float(rth_mean.max() - rth_mean.min())
    dp_span = float(dp_mean.max() - dp_mean.min())
    rth_norm = (
        (rth_mean - rth_mean.min()) / rth_span
        if rth_span > 1e-12
        else np.zeros_like(rth_mean)
    )
    dp_norm = (
        (dp_mean - dp_mean.min()) / dp_span
        if dp_span > 1e-12
        else np.zeros_like(dp_mean)
    )

    scores = thermal_weight * rth_norm + (1.0 - thermal_weight) * dp_norm
    k = min(top_k, len(configs))
    top_indices = np.argsort(scores)[:k]

    candidates = [
        OptimizationCandidate(
            rank=rank,
            config=configs[int(idx)],
            score=float(scores[int(idx)]),
            rth_mean=float(rth_mean[int(idx)]),
            rth_lower_2sigma=float(rth["lower_2sigma"][int(idx)]),
            rth_upper_2sigma=float(rth["upper_2sigma"][int(idx)]),
            dp_mean=float(dp_mean[int(idx)]),
            dp_lower_2sigma=float(dp["lower_2sigma"][int(idx)]),
            dp_upper_2sigma=float(dp["upper_2sigma"][int(idx)]),
        )
        for rank, idx in enumerate(top_indices, start=1)
    ]

    verification: dict[str, Any] | None = None
    if verify:
        from cfd.run_openfoam import run_case

        best = candidates[0]
        verification = run_case(best.config, verify_dir, timeout_s=timeout_s)

    return OptimizationResult(
        candidates=candidates,
        n_evaluated=len(configs),
        thermal_weight=float(thermal_weight),
        locked_params=locked,
        transforms=transforms,
        verification=verification,
    )


def format_top_candidates_table(result: OptimizationResult) -> str:
    """Format optimization summary and top candidates into an aligned ASCII table."""
    lines: list[str] = []
    dp_weight = 1.0 - result.thermal_weight
    lock_desc = (
        ", ".join(f"{k}={v:.4g}" for k, v in result.locked_params.items())
        if result.locked_params
        else "none"
    )
    lines.append(
        f"Evaluated {result.n_evaluated:,} valid HeatsinkConfig candidates "
        f"| weights: R_th={result.thermal_weight:.2f}, dP={dp_weight:.2f} "
        f"| locked: {lock_desc}"
    )
    lines.append(
        f"Surrogate transforms: R_th_C_W={result.transforms['R_th_C_W']}, "
        f"dP_Pa={result.transforms['dP_Pa']}"
    )
    lines.append("")

    header = (
        f"{'Rank':>4} | {'H_f(mm)':>7} | {'s(mm)':>6} | {'t_f(mm)':>7} | "
        f"{'U_in(m/s)':>9} | {'off_x(mm)':>9} | {'Fins':>4} | "
        f"{'R_th [±2σ] (C/W)':>24} | {'dP [±2σ] (Pa)':>24} | {'Score':>7}"
    )
    sep = "-" * len(header)
    lines.append(header)
    lines.append(sep)

    for c in result.candidates:
        cfg = c.config
        rth_str = f"{c.rth_mean:6.3f} [{c.rth_lower_2sigma:5.3f}, {c.rth_upper_2sigma:5.3f}]"
        dp_str = f"{c.dp_mean:+6.3f} [{c.dp_lower_2sigma:+5.2f}, {c.dp_upper_2sigma:+5.2f}]"
        lines.append(
            f"{c.rank:>4} | {cfg.fin_height_mm:>7.2f} | {cfg.fin_spacing_mm:>6.2f} | "
            f"{cfg.fin_thickness_mm:>7.2f} | {cfg.inlet_velocity_ms:>9.2f} | "
            f"{cfg.fan_offset_x_mm:>+9.2f} | {cfg.num_fins:>4d} | "
            f"{rth_str:>24} | {dp_str:>24} | {c.score:>7.4f}"
        )

    return "\n".join(lines)


def format_verification_comparison(
    best: OptimizationCandidate,
    verification: dict[str, Any],
    verify_dir: Path,
) -> str:
    """Format a side-by-side table comparing surrogate predictions (±2σ) vs. OpenFOAM KPIs."""
    lines: list[str] = []
    converged = bool(verification.get("converged", False))
    runtime_s = verification.get("runtime_s")
    t_max_k = verification.get("T_max_K")

    lines.append("")
    lines.append(f"=== OpenFOAM Verification of #1 Candidate ({verify_dir}) ===")
    lines.append(
        f"Design: H_f={best.config.fin_height_mm:.2f} mm, s={best.config.fin_spacing_mm:.2f} mm, "
        f"t_f={best.config.fin_thickness_mm:.2f} mm, U_in={best.config.inlet_velocity_ms:.2f} m/s, "
        f"off_x={best.config.fan_offset_x_mm:+.2f} mm (fins={best.config.num_fins})"
    )
    lines.append(
        f"Status: converged={converged} | T_max={t_max_k} K | runtime={runtime_s} s"
    )
    lines.append("")

    header = (
        f"{'Metric':<14} | {'Predicted':>10} | {'Predicted ±2σ':>20} | "
        f"{'True OpenFOAM':>13} | {'Abs Error':>10} | {'In ±2σ':>6}"
    )
    sep = "-" * len(header)
    lines.append(header)
    lines.append(sep)

    rows = [
        (
            "R_th_C_W (C/W)",
            best.rth_mean,
            best.rth_lower_2sigma,
            best.rth_upper_2sigma,
            verification.get("R_th_C_W"),
        ),
        (
            "dP_Pa (Pa)",
            best.dp_mean,
            best.dp_lower_2sigma,
            best.dp_upper_2sigma,
            verification.get("dP_Pa"),
        ),
    ]

    for label, pred_mean, pred_lo, pred_hi, true_val in rows:
        interval_str = f"[{pred_lo:+.4f}, {pred_hi:+.4f}]"
        if true_val is None:
            true_str = "N/A"
            err_str = "N/A"
            in_str = "N/A"
        else:
            true_f = float(true_val)
            err = abs(true_f - pred_mean)
            inside = pred_lo <= true_f <= pred_hi
            true_str = f"{true_f:.4f}"
            err_str = f"{err:.4f}"
            in_str = "YES" if inside else "NO"

        lines.append(
            f"{label:<14} | {pred_mean:>10.4f} | {interval_str:>20} | "
            f"{true_str:>13} | {err_str:>10} | {in_str:>6}"
        )

    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Search valid heatsink designs using trained GP surrogates."
    )
    parser.add_argument(
        "--n-candidates",
        type=int,
        default=5000,
        help="Number of valid HeatsinkConfig candidates to evaluate (default: 5000).",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Number of top candidates to display (default: 5).",
    )
    parser.add_argument(
        "--thermal-weight",
        type=float,
        default=0.6,
        help="Weight on normalized R_th_C_W in [0, 1]; dP weight is 1 - thermal_weight (default: 0.6).",
    )
    parser.add_argument(
        "--lock-fan-offset",
        type=float,
        default=None,
        help="Optional fixed fan_offset_x_mm constraint in [-25.0, 25.0] (mm).",
    )
    parser.add_argument(
        "--lock-velocity",
        type=float,
        default=None,
        help="Optional fixed inlet_velocity_ms constraint in [0.8, 5.0] (m/s).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for candidate sampling (default: 42).",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=DEFAULT_ARTIFACTS_DIR,
        help=f"Directory containing trained surrogate artifacts (default: {DEFAULT_ARTIFACTS_DIR}).",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run the #1 candidate through OpenFOAM (cfd/run_openfoam.py) and compare KPIs.",
    )
    parser.add_argument(
        "--verify-dir",
        type=Path,
        default=DEFAULT_VERIFY_DIR,
        help=f"OpenFOAM verification output directory (default: {DEFAULT_VERIFY_DIR}).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="OpenFOAM verification timeout in seconds (default: 300).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    result = optimize_designs(
        n_candidates=args.n_candidates,
        top_k=args.top_k,
        thermal_weight=args.thermal_weight,
        lock_fan_offset=args.lock_fan_offset,
        lock_velocity=args.lock_velocity,
        seed=args.seed,
        artifacts_dir=args.artifacts_dir,
        verify=args.verify,
        verify_dir=args.verify_dir,
        timeout_s=args.timeout,
    )

    print(format_top_candidates_table(result))
    if result.verification is not None:
        print(
            format_verification_comparison(
                result.candidates[0],
                result.verification,
                args.verify_dir,
            )
        )


if __name__ == "__main__":
    main()
