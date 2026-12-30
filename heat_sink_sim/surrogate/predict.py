"""Surrogate inference helpers for predicting heatsink R_th_C_W and dP_Pa."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import sys
from typing import Any

import joblib
import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.preprocessing import StandardScaler

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import HeatsinkConfig
from surrogate.transforms import inverse_transform

DEFAULT_ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"


@dataclass(frozen=True)
class SurrogateBundle:
    """Loaded GP surrogate models, input scaler, and metadata."""

    gp_rth: GaussianProcessRegressor
    gp_dp: GaussianProcessRegressor
    scaler: StandardScaler
    metadata: dict[str, Any]


@lru_cache(maxsize=4)
def _load_bundle_cached(resolved_dir: str) -> SurrogateBundle:
    artifacts_dir = Path(resolved_dir)
    metadata_path = artifacts_dir / "metadata.json"
    if not metadata_path.exists():
        raise FileNotFoundError(
            f"Surrogate metadata not found at {metadata_path}. "
            "Run `python surrogate/train.py` first to generate artifacts."
        )

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    gp_rth = joblib.load(artifacts_dir / "gp_rth.joblib")
    gp_dp = joblib.load(artifacts_dir / "gp_dp.joblib")
    scaler = joblib.load(artifacts_dir / "scaler.joblib")
    return SurrogateBundle(gp_rth=gp_rth, gp_dp=gp_dp, scaler=scaler, metadata=metadata)


def load_artifacts(artifacts_dir: Path | str | None = None) -> SurrogateBundle:
    """Load trained surrogate artifacts from disk (cached by directory path)."""
    target_dir = Path(artifacts_dir) if artifacts_dir is not None else DEFAULT_ARTIFACTS_DIR
    return _load_bundle_cached(str(target_dir.resolve()))


def clear_artifact_cache() -> None:
    """Clear the cached surrogate bundles (useful after retraining artifacts)."""
    _load_bundle_cached.cache_clear()


def _predict_target_arrays(
    gp: GaussianProcessRegressor,
    X_scaled: np.ndarray,
    transform: str,
) -> dict[str, np.ndarray]:
    mu_z, std_z = gp.predict(X_scaled, return_std=True)
    mean = inverse_transform(mu_z, transform)
    lower_2sigma = inverse_transform(mu_z - 2.0 * std_z, transform)
    upper_2sigma = inverse_transform(mu_z + 2.0 * std_z, transform)
    # Exact std for identity transform; symmetric ±2σ half-width / 2 for nonlinear transforms.
    approx_std = (upper_2sigma - lower_2sigma) / 4.0
    return {
        "mean": mean,
        "std": approx_std,
        "lower_2sigma": lower_2sigma,
        "upper_2sigma": upper_2sigma,
    }


def predict_batch(
    X: np.ndarray,
    artifacts_dir: Path | str | None = None,
) -> dict[str, dict[str, np.ndarray]]:
    """Predict R_th_C_W and dP_Pa (mean, std, ±2σ bounds) for a 2D array of designs."""
    bundle = load_artifacts(artifacts_dir)
    X_arr = np.asarray(X, dtype=float)
    if X_arr.ndim != 2 or X_arr.shape[1] != len(bundle.metadata["feature_names"]):
        raise ValueError(
            f"Expected 2D input with {len(bundle.metadata['feature_names'])} columns "
            f"({bundle.metadata['feature_names']}), got shape {X_arr.shape}."
        )

    X_scaled = bundle.scaler.transform(X_arr)
    transforms = bundle.metadata["transforms"]
    return {
        "R_th_C_W": _predict_target_arrays(bundle.gp_rth, X_scaled, transforms["R_th_C_W"]),
        "dP_Pa": _predict_target_arrays(bundle.gp_dp, X_scaled, transforms["dP_Pa"]),
    }


def predict_design(
    config: HeatsinkConfig,
    artifacts_dir: Path | str | None = None,
) -> dict[str, dict[str, float]]:
    """Predict thermal resistance (R_th_C_W) and pressure drop (dP_Pa) with ±2σ bounds."""
    if not isinstance(config, HeatsinkConfig):
        raise TypeError(f"Expected a HeatsinkConfig instance, got {type(config).__name__}.")

    bundle = load_artifacts(artifacts_dir)
    feature_names: list[str] = bundle.metadata["feature_names"]
    X = np.array([[float(getattr(config, name)) for name in feature_names]], dtype=float)

    batch_preds = predict_batch(X, artifacts_dir=artifacts_dir)
    return {
        target: {
            "mean": float(vals["mean"][0]),
            "std": float(vals["std"][0]),
            "lower_2sigma": float(vals["lower_2sigma"][0]),
            "upper_2sigma": float(vals["upper_2sigma"][0]),
        }
        for target, vals in batch_preds.items()
    }


if __name__ == "__main__":
    default_cfg = HeatsinkConfig()
    prediction = predict_design(default_cfg)
    print(json.dumps(prediction, indent=2))
