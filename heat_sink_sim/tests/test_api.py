"""FastAPI TestClient tests for /health, /predict, /optimize, /simulate, and /jobs/{job_id}."""

from __future__ import annotations

import math
import time

from fastapi.testclient import TestClient
import pytest

import api.main as api_main
from api.main import app


@pytest.fixture()
def client():
    api_main.JOBS.clear()
    with TestClient(app) as test_client:
        yield test_client
    api_main.JOBS.clear()


def test_health_endpoint(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "model_loaded": True}


def test_predict_default_and_custom_config(client: TestClient):
    t0 = time.perf_counter()
    resp = client.post(
        "/predict",
        json={
            "fin_height_mm": 35.0,
            "fin_spacing_mm": 3.0,
            "fin_thickness_mm": 1.5,
            "inlet_velocity_ms": 3.0,
            "fan_offset_x_mm": 0.0,
        },
    )
    elapsed_s = time.perf_counter() - t0

    assert resp.status_code == 200
    assert elapsed_s < 1.0

    data = resp.json()
    assert set(data.keys()) == {"R_th_C_W", "dP_Pa"}
    for key in ("R_th_C_W", "dP_Pa"):
        entry = data[key]
        assert set(entry.keys()) == {"mean", "std", "lower_2sigma", "upper_2sigma"}
        assert all(math.isfinite(v) for v in entry.values())
        assert entry["lower_2sigma"] <= entry["mean"] <= entry["upper_2sigma"]
        assert entry["std"] >= 0.0

    assert data["R_th_C_W"]["lower_2sigma"] > 0.0


def test_predict_rejects_invalid_heatsink_config(client: TestClient):
    # Violates fin_height_mm + base_thick_mm < enc_height_mm - 2.0
    resp = client.post(
        "/predict",
        json={
            "fin_height_mm": 50.0,
            "base_thick_mm": 15.0,
            "enc_height_mm": 65.0,
        },
    )
    assert resp.status_code == 422


def test_optimize_default_returns_top_5_candidates(client: TestClient):
    resp = client.post("/optimize", json={})
    assert resp.status_code == 200

    data = resp.json()
    assert data["n_evaluated"] == 5000
    assert data["thermal_weight"] == pytest.approx(0.6)
    assert data["locked_params"] == {}
    assert data["transforms"] == {"R_th_C_W": "log", "dP_Pa": "signed_log1p"}

    candidates = data["candidates"]
    assert len(candidates) == 5
    scores = [c["score"] for c in candidates]
    assert scores == sorted(scores)
    for rank, cand in enumerate(candidates, start=1):
        assert cand["rank"] == rank
        assert cand["num_fins"] >= 2
        assert cand["R_th_C_W"]["lower_2sigma"] <= cand["R_th_C_W"]["mean"] <= cand["R_th_C_W"]["upper_2sigma"]
        assert cand["dP_Pa"]["lower_2sigma"] <= cand["dP_Pa"]["mean"] <= cand["dP_Pa"]["upper_2sigma"]


def test_optimize_with_locked_constraints(client: TestClient):
    resp = client.post(
        "/optimize",
        json={
            "thermal_weight": 0.75,
            "lock_fan_offset": 0.0,
            "lock_velocity": 3.5,
        },
    )
    assert resp.status_code == 200

    data = resp.json()
    assert data["thermal_weight"] == pytest.approx(0.75)
    assert data["locked_params"] == {
        "fan_offset_x_mm": 0.0,
        "inlet_velocity_ms": 3.5,
    }
    assert len(data["candidates"]) == 5
    for cand in data["candidates"]:
        assert cand["config"]["fan_offset_x_mm"] == pytest.approx(0.0)
        assert cand["config"]["inlet_velocity_ms"] == pytest.approx(3.5)


def test_optimize_rejects_out_of_range_constraints(client: TestClient):
    resp = client.post("/optimize", json={"thermal_weight": 1.5})
    assert resp.status_code == 422

    resp2 = client.post("/optimize", json={"lock_velocity": 10.0})
    assert resp2.status_code == 422


def test_simulate_and_job_status_lifecycle(client: TestClient, monkeypatch, tmp_path):
    monkeypatch.setattr(api_main, "API_JOBS_DIR", tmp_path / "api_jobs")

    def fake_run_case(config, run_dir):
        return {
            **config.model_dump(),
            "R_th_C_W": 0.5123,
            "dP_Pa": 0.42,
            "T_max_K": 323.765,
            "converged": True,
            "runtime_s": 18.4,
        }

    monkeypatch.setattr(api_main, "run_case", fake_run_case)

    resp = client.post("/simulate", json={"fin_height_mm": 35.0, "inlet_velocity_ms": 3.5})
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    assert isinstance(job_id, str) and len(job_id) > 0

    # TestClient executes FastAPI BackgroundTasks synchronously before returning
    job_resp = client.get(f"/jobs/{job_id}")
    assert job_resp.status_code == 200
    job = job_resp.json()
    assert job["job_id"] == job_id
    assert job["status"] == "done"
    assert job["error"] is None
    assert job["kpis"] == {
        "R_th_C_W": 0.5123,
        "dP_Pa": 0.42,
        "T_max_K": 323.765,
        "converged": True,
        "runtime_s": 18.4,
    }


def test_get_unknown_job_returns_404(client: TestClient):
    resp = client.get("/jobs/nonexistent-id")
    assert resp.status_code == 404


@pytest.mark.parametrize(
    "origin",
    ["http://localhost:5173", "http://127.0.0.1:5173"],
)
def test_cors_allows_vite_dev_origins(client: TestClient, origin: str):
    preflight = client.options(
        "/predict",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == origin

    health_resp = client.get("/health", headers={"Origin": origin})
    assert health_resp.status_code == 200
    assert health_resp.headers.get("access-control-allow-origin") == origin
