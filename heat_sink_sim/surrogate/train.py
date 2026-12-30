"""Train Gaussian Process surrogates for heatsink thermal resistance and pressure drop."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import HeatsinkConfig
from surrogate.transforms import (
    SUPPORTED_TRANSFORMS,
    forward_transform,
    inverse_transform,
)

FEATURE_NAMES: tuple[str, ...] = (
    "fin_height_mm",
    "fin_spacing_mm",
    "fin_thickness_mm",
    "inlet_velocity_ms",
    "fan_offset_x_mm",
)

TARGET_RTH = "R_th_C_W"
TARGET_DP = "dP_Pa"

DEFAULT_DATA_PATH = PROJECT_ROOT / "data" / "cfd_dataset.csv"
DEFAULT_ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"


def _design_space_bounds() -> dict[str, list[float]]:
    """Extract parameter bounds from HeatsinkConfig field metadata."""
    bounds: dict[str, list[float]] = {}
    for name in FEATURE_NAMES:
        field_info = HeatsinkConfig.model_fields[name]
        low: float | None = None
        high: float | None = None
        for meta in field_info.metadata:
            if hasattr(meta, "ge") and meta.ge is not None:
                low = float(meta.ge)
            if hasattr(meta, "le") and meta.le is not None:
                high = float(meta.le)
        if low is None or high is None:
            raise ValueError(f"Could not determine [ge, le] bounds for feature {name!r}.")
        bounds[name] = [low, high]
    return bounds


def load_converged_dataset(csv_path: Path) -> tuple[pd.DataFrame, int]:
    """Load CFD dataset CSV and filter to converged rows with valid numeric targets."""
    df_raw = pd.read_csv(csv_path)
    n_total = len(df_raw)

    if "converged" not in df_raw.columns:
        raise ValueError(f"Column 'converged' not found in {csv_path}.")

    converged_mask = df_raw["converged"].map(
        lambda v: v is True or str(v).strip().lower() == "true"
    )
    df = df_raw.loc[converged_mask].copy()

    required_cols = [*FEATURE_NAMES, TARGET_RTH, TARGET_DP]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns in {csv_path}: {missing}")

    for col in required_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=required_cols).reset_index(drop=True)

    if len(df) < 5:
        raise ValueError(
            f"Need at least 5 converged samples to train/test split; found {len(df)} in {csv_path}."
        )
    return df, n_total


def build_gp_regressor(
    n_features: int,
    *,
    ard: bool = False,
    n_restarts_optimizer: int = 10,
    random_state: int = 42,
) -> GaussianProcessRegressor:
    """Create a ConstantKernel * Matern(nu=2.5) + WhiteKernel GaussianProcessRegressor."""
    length_scale: float | np.ndarray = np.ones(n_features, dtype=float) if ard else 1.0
    kernel = (
        ConstantKernel(1.0, (1e-2, 1e3))
        * Matern(length_scale=length_scale, length_scale_bounds=(1e-2, 1e3), nu=2.5)
        + WhiteKernel(noise_level=1e-3, noise_level_bounds=(1e-8, 1.0))
    )
    return GaussianProcessRegressor(
        kernel=kernel,
        n_restarts_optimizer=n_restarts_optimizer,
        normalize_y=True,
        random_state=random_state,
    )


def evaluate_model(
    gp: GaussianProcessRegressor,
    X_test_scaled: np.ndarray,
    y_test: np.ndarray,
    transform: str,
) -> dict[str, float]:
    """Compute held-out test metrics in physical units (R^2, RMSE, Mean Rel Error %, ±2σ coverage %)."""
    mu_z, std_z = gp.predict(X_test_scaled, return_std=True)
    y_pred = inverse_transform(mu_z, transform)
    lower_2sigma = inverse_transform(mu_z - 2.0 * std_z, transform)
    upper_2sigma = inverse_transform(mu_z + 2.0 * std_z, transform)

    r2 = float(r2_score(y_test, y_pred))
    rmse = float(root_mean_squared_error(y_test, y_pred))

    nonzero = np.abs(y_test) > 1e-8
    if np.any(nonzero):
        mean_rel_error_pct = float(
            np.mean(np.abs(y_test[nonzero] - y_pred[nonzero]) / np.abs(y_test[nonzero])) * 100.0
        )
    else:
        mean_rel_error_pct = float("nan")

    coverage_2sigma_pct = float(
        np.mean((y_test >= lower_2sigma) & (y_test <= upper_2sigma)) * 100.0
    )

    return {
        "r2": r2,
        "rmse": rmse,
        "mean_rel_error_pct": mean_rel_error_pct,
        "coverage_2sigma_pct": coverage_2sigma_pct,
    }


def _print_metrics(label: str, unit: str, transform: str, metrics: dict[str, float]) -> None:
    print(f"\n[{label} ({unit}) | transform={transform}]")
    print(f"  R^2             : {metrics['r2']:.4f}")
    print(f"  RMSE            : {metrics['rmse']:.4f} {unit}")
    print(f"  Mean Rel Error  : {metrics['mean_rel_error_pct']:.2f}%")
    print(f"  ±2σ Coverage    : {metrics['coverage_2sigma_pct']:.1f}%")


def train_surrogates(
    *,
    data_path: Path = DEFAULT_DATA_PATH,
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
    test_size: float = 0.2,
    random_state: int = 42,
    rth_transform: str = "log",
    dp_transform: str = "signed_log1p",
    ard: bool = False,
    n_restarts_optimizer: int = 10,
) -> dict[str, Any]:
    """Train GP surrogates for R_th_C_W and dP_Pa, print test metrics, and save artifacts."""
    df, n_total = load_converged_dataset(data_path)

    X = df.loc[:, list(FEATURE_NAMES)].to_numpy(dtype=float)
    y_rth = df[TARGET_RTH].to_numpy(dtype=float)
    y_dp = df[TARGET_DP].to_numpy(dtype=float)

    X_train, X_test, yr_train, yr_test, yp_train, yp_test = train_test_split(
        X, y_rth, y_dp, test_size=test_size, random_state=random_state
    )

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    yr_train_t = forward_transform(yr_train, rth_transform)
    yp_train_t = forward_transform(yp_train, dp_transform)

    gp_rth = build_gp_regressor(
        X_train_scaled.shape[1],
        ard=ard,
        n_restarts_optimizer=n_restarts_optimizer,
        random_state=random_state,
    )
    gp_rth.fit(X_train_scaled, yr_train_t)

    gp_dp = build_gp_regressor(
        X_train_scaled.shape[1],
        ard=ard,
        n_restarts_optimizer=n_restarts_optimizer,
        random_state=random_state,
    )
    gp_dp.fit(X_train_scaled, yp_train_t)

    metrics_rth = evaluate_model(gp_rth, X_test_scaled, yr_test, rth_transform)
    metrics_dp = evaluate_model(gp_dp, X_test_scaled, yp_test, dp_transform)

    print(
        f"Loaded {len(df)}/{n_total} converged CFD samples from {data_path} "
        f"(train={len(X_train)}, test={len(X_test)})"
    )
    _print_metrics(TARGET_RTH, "C/W", rth_transform, metrics_rth)
    _print_metrics(TARGET_DP, "Pa", dp_transform, metrics_dp)

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(gp_rth, artifacts_dir / "gp_rth.joblib")
    joblib.dump(gp_dp, artifacts_dir / "gp_dp.joblib")
    joblib.dump(scaler, artifacts_dir / "scaler.joblib")

    observed_bounds = {
        name: [float(df[name].min()), float(df[name].max())] for name in FEATURE_NAMES
    }

    metadata: dict[str, Any] = {
        "feature_names": list(FEATURE_NAMES),
        "bounds": _design_space_bounds(),
        "observed_bounds": observed_bounds,
        "transforms": {
            TARGET_RTH: rth_transform,
            TARGET_DP: dp_transform,
        },
        "metrics": {
            TARGET_RTH: metrics_rth,
            TARGET_DP: metrics_dp,
        },
        "kernels": {
            TARGET_RTH: str(gp_rth.kernel_),
            TARGET_DP: str(gp_dp.kernel_),
        },
        "dataset": {
            "source_csv": str(data_path),
            "n_total_rows": n_total,
            "n_converged_rows": int(len(df)),
            "n_train": int(len(X_train)),
            "n_test": int(len(X_test)),
            "test_size": float(test_size),
            "random_state": int(random_state),
            "ard": bool(ard),
        },
    }

    metadata_path = artifacts_dir / "metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved artifacts to {artifacts_dir}")

    return metadata


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train Gaussian Process surrogates on converged OpenFOAM CFD results."
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=DEFAULT_DATA_PATH,
        help=f"Path to CFD dataset CSV (default: {DEFAULT_DATA_PATH}).",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=DEFAULT_ARTIFACTS_DIR,
        help=f"Directory to save joblib models and metadata.json (default: {DEFAULT_ARTIFACTS_DIR}).",
    )
    parser.add_argument(
        "--test-size",
        type=float,
        default=0.2,
        help="Fraction of converged samples held out for testing (default: 0.2).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for train/test split and GP optimizer restarts (default: 42).",
    )
    parser.add_argument(
        "--rth-transform",
        choices=SUPPORTED_TRANSFORMS,
        default="log",
        help="Target transform for R_th_C_W (default: log).",
    )
    parser.add_argument(
        "--dp-transform",
        choices=SUPPORTED_TRANSFORMS,
        default="signed_log1p",
        help="Target transform for dP_Pa (default: signed_log1p).",
    )
    parser.add_argument(
        "--ard",
        action="store_true",
        help="Use per-feature ARD length scales instead of isotropic Matern length scale.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    train_surrogates(
        data_path=args.data,
        artifacts_dir=args.artifacts_dir,
        test_size=args.test_size,
        random_state=args.seed,
        rth_transform=args.rth_transform,
        dp_transform=args.dp_transform,
        ard=args.ard,
    )


if __name__ == "__main__":
    main()
