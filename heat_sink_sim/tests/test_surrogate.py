"""Unit tests for GP surrogate training and inference."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from config import HeatsinkConfig
from surrogate.predict import clear_artifact_cache, predict_batch, predict_design
from surrogate.train import FEATURE_NAMES, load_converged_dataset, train_surrogates
from surrogate.transforms import forward_transform, inverse_transform


@pytest.mark.parametrize(
    ("transform", "values"),
    [
        ("none", [-1.2, 0.0, 0.4, 5.4]),
        ("log", [0.35, 1.0, 2.22]),
        ("signed_log1p", [-1.2, -0.2, 0.0, 0.1, 3.2, 5.4]),
    ],
)
def test_transforms_round_trip(transform: str, values: list[float]):
    arr = np.array(values, dtype=float)
    z = forward_transform(arr, transform)
    recovered = inverse_transform(z, transform)
    assert np.all(np.isfinite(z))
    assert np.allclose(recovered, arr, atol=1e-12)


def test_log_transform_rejects_non_positive():
    with pytest.raises(ValueError, match="non-positive"):
        forward_transform(np.array([-1.2, 0.5]), "log")


def test_load_converged_dataset_filters_unconverged(tmp_path: Path):
    src = Path("data/cfd_dataset.csv")
    df = pd.read_csv(src)
    # Mark two rows as unconverged (both boolean False and string "False")
    df = df.copy()
    df["converged"] = df["converged"].astype(object)
    df.loc[0, "converged"] = False
    df.loc[1, "converged"] = "false"
    csv_path = tmp_path / "mixed.csv"
    df.to_csv(csv_path, index=False)

    filtered, n_total = load_converged_dataset(csv_path)
    assert n_total == len(df)
    assert len(filtered) == len(df) - 2


def test_train_surrogates_writes_artifacts_and_metadata(tmp_path: Path):
    artifacts_dir = tmp_path / "artifacts"
    metadata = train_surrogates(
        data_path=Path("data/cfd_dataset.csv"),
        artifacts_dir=artifacts_dir,
        test_size=0.2,
        random_state=42,
    )

    for fname in ("gp_rth.joblib", "gp_dp.joblib", "scaler.joblib", "metadata.json"):
        path = artifacts_dir / fname
        assert path.exists(), f"Missing artifact {fname}"
        assert path.stat().st_size > 0

    disk_meta = json.loads((artifacts_dir / "metadata.json").read_text(encoding="utf-8"))
    assert disk_meta == metadata
    assert disk_meta["feature_names"] == list(FEATURE_NAMES)
    assert set(disk_meta["bounds"].keys()) == set(FEATURE_NAMES)
    assert disk_meta["transforms"]["R_th_C_W"] == "log"
    assert disk_meta["transforms"]["dP_Pa"] == "signed_log1p"

    for target in ("R_th_C_W", "dP_Pa"):
        m = disk_meta["metrics"][target]
        assert math.isfinite(m["r2"])
        assert math.isfinite(m["rmse"]) and m["rmse"] >= 0.0
        assert math.isfinite(m["mean_rel_error_pct"]) and m["mean_rel_error_pct"] >= 0.0
        assert 0.0 <= m["coverage_2sigma_pct"] <= 100.0


def test_predict_design_on_saved_artifacts():
    clear_artifact_cache()
    cfg = HeatsinkConfig()
    pred = predict_design(cfg)

    assert set(pred.keys()) == {"R_th_C_W", "dP_Pa"}
    for target in ("R_th_C_W", "dP_Pa"):
        entry = pred[target]
        assert set(entry.keys()) == {"mean", "std", "lower_2sigma", "upper_2sigma"}
        for v in entry.values():
            assert isinstance(v, float)
            assert math.isfinite(v)
        assert entry["lower_2sigma"] <= entry["mean"] <= entry["upper_2sigma"]
        assert entry["std"] >= 0.0

    # Thermal resistance is strictly positive under log transform
    assert pred["R_th_C_W"]["lower_2sigma"] > 0.0


def test_predict_design_matches_predict_batch_and_rejects_bad_type():
    cfg_a = HeatsinkConfig(fin_height_mm=20.0, fin_spacing_mm=5.0, inlet_velocity_ms=1.2)
    cfg_b = HeatsinkConfig(fin_height_mm=45.0, fin_spacing_mm=1.8, inlet_velocity_ms=4.5)

    pred_a = predict_design(cfg_a)
    pred_b = predict_design(cfg_b)
    # Tall dense fins + fast flow should give lower thermal resistance than short sparse fins + slow flow
    assert pred_b["R_th_C_W"]["mean"] < pred_a["R_th_C_W"]["mean"]
    assert pred_b["dP_Pa"]["mean"] > pred_a["dP_Pa"]["mean"]

    X = np.array(
        [
            [getattr(cfg_a, f) for f in FEATURE_NAMES],
            [getattr(cfg_b, f) for f in FEATURE_NAMES],
        ],
        dtype=float,
    )
    batch = predict_batch(X)
    assert batch["R_th_C_W"]["mean"][0] == pytest.approx(pred_a["R_th_C_W"]["mean"])
    assert batch["dP_Pa"]["upper_2sigma"][1] == pytest.approx(pred_b["dP_Pa"]["upper_2sigma"])

    with pytest.raises(TypeError, match="HeatsinkConfig"):
        predict_design({"fin_height_mm": 30.0})  # type: ignore[arg-type]
