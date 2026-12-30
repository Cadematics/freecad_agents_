"""Unit tests for surrogate-based heatsink optimizer."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from optimizer.optimize import (
    format_top_candidates_table,
    format_verification_comparison,
    main,
    optimize_designs,
)


def test_optimize_designs_default_returns_sorted_top5():
    result = optimize_designs(n_candidates=200, top_k=5, thermal_weight=0.6, seed=42)

    assert result.n_evaluated == 200
    assert len(result.candidates) == 5
    assert result.transforms == {"R_th_C_W": "log", "dP_Pa": "signed_log1p"}
    assert result.verification is None

    scores = [c.score for c in result.candidates]
    assert scores == sorted(scores)
    for expected_rank, cand in enumerate(result.candidates, start=1):
        assert cand.rank == expected_rank
        assert 0.0 <= cand.score <= 1.0
        assert cand.rth_lower_2sigma <= cand.rth_mean <= cand.rth_upper_2sigma
        assert cand.dp_lower_2sigma <= cand.dp_mean <= cand.dp_upper_2sigma
        assert cand.rth_lower_2sigma > 0.0
        assert math.isfinite(cand.dp_mean)

    table = format_top_candidates_table(result)
    assert "Evaluated 200 valid HeatsinkConfig candidates" in table
    assert "R_th_C_W=log, dP_Pa=signed_log1p" in table


def test_optimize_designs_respects_locked_constraints():
    result = optimize_designs(
        n_candidates=250,
        top_k=5,
        thermal_weight=0.75,
        lock_fan_offset=-12.5,
        lock_velocity=3.2,
        seed=7,
    )

    assert result.locked_params == {
        "fan_offset_x_mm": -12.5,
        "inlet_velocity_ms": 3.2,
    }
    for cand in result.candidates:
        assert cand.config.fan_offset_x_mm == pytest.approx(-12.5)
        assert cand.config.inlet_velocity_ms == pytest.approx(3.2)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"thermal_weight": -0.1},
        {"thermal_weight": 1.1},
        {"lock_fan_offset": 30.0},
        {"lock_fan_offset": -30.0},
        {"lock_velocity": 0.5},
        {"lock_velocity": 6.0},
    ],
)
def test_optimize_designs_rejects_invalid_constraints(kwargs):
    with pytest.raises(ValueError):
        optimize_designs(n_candidates=50, **kwargs)


def test_optimize_verify_invokes_openfoam_and_formats_comparison(monkeypatch, tmp_path: Path, capsys):
    calls: list[tuple[object, Path, int]] = []

    def fake_run_case(config, run_dir, timeout_s=300):
        calls.append((config, Path(run_dir), timeout_s))
        return {
            **config.model_dump(),
            "R_th_C_W": 0.45,
            "dP_Pa": 0.50,
            "T_max_K": 320.65,
            "converged": True,
            "runtime_s": 21.5,
        }

    import cfd.run_openfoam as run_openfoam_mod

    monkeypatch.setattr(run_openfoam_mod, "run_case", fake_run_case)

    verify_dir = tmp_path / "verify_best"
    main(
        [
            "--n-candidates",
            "100",
            "--thermal-weight",
            "0.6",
            "--verify",
            "--verify-dir",
            str(verify_dir),
        ]
    )

    assert len(calls) == 1
    assert calls[0][1] == verify_dir

    out = capsys.readouterr().out
    assert "OpenFOAM Verification of #1 Candidate" in out
    assert "True OpenFOAM" in out
    assert "R_th_C_W (C/W)" in out
    assert "dP_Pa (Pa)" in out


def test_format_verification_handles_unconverged():
    result = optimize_designs(n_candidates=50, top_k=1, seed=42)
    text = format_verification_comparison(
        result.candidates[0],
        {"R_th_C_W": None, "dP_Pa": None, "T_max_K": None, "converged": False, "runtime_s": 10.0},
        Path("cfd/runs/verify_best"),
    )
    assert "converged=False" in text
    assert "N/A" in text
