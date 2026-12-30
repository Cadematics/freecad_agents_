"""FastAPI backend for heatsink surrogate prediction, optimization, and OpenFOAM CFD jobs."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import sys
import threading
from typing import Any, Literal
import uuid

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cfd.run_openfoam import run_case
from config import HeatsinkConfig
from optimizer.optimize import optimize_designs
from surrogate.predict import load_artifacts, predict_design

API_JOBS_DIR = PROJECT_ROOT / "cfd" / "runs" / "api_jobs"

JobStatus = Literal["queued", "running", "done", "failed"]


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    model_loaded: bool


class TargetPrediction(BaseModel):
    mean: float
    std: float
    lower_2sigma: float
    upper_2sigma: float


class IntervalPrediction(BaseModel):
    mean: float
    lower_2sigma: float
    upper_2sigma: float


class PredictResponse(BaseModel):
    R_th_C_W: TargetPrediction
    dP_Pa: TargetPrediction


class OptimizeRequest(BaseModel):
    thermal_weight: float = Field(default=0.6, ge=0.0, le=1.0)
    lock_fan_offset: float | None = Field(default=None, ge=-25.0, le=25.0)
    lock_velocity: float | None = Field(default=None, ge=0.8, le=5.0)
    n_candidates: int = Field(default=5000, ge=10, le=50000)
    top_k: int = Field(default=5, ge=1, le=50)
    seed: int = Field(default=42)


class OptimizeCandidateResponse(BaseModel):
    rank: int
    config: HeatsinkConfig
    num_fins: int
    score: float
    R_th_C_W: IntervalPrediction
    dP_Pa: IntervalPrediction


class OptimizeResponse(BaseModel):
    n_evaluated: int
    thermal_weight: float
    locked_params: dict[str, float]
    transforms: dict[str, str]
    candidates: list[OptimizeCandidateResponse]


class SimulateResponse(BaseModel):
    job_id: str


class JobStatusResponse(BaseModel):
    job_id: str
    status: JobStatus
    config: dict[str, Any]
    run_dir: str
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    kpis: dict[str, Any] | None = None
    error: str | None = None


_JOBS_LOCK = threading.Lock()
JOBS: dict[str, dict[str, Any]] = {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_model_loaded() -> bool:
    try:
        load_artifacts()
        return True
    except FileNotFoundError:
        return False


def _run_simulation_job(job_id: str, config: HeatsinkConfig, run_dir: Path) -> None:
    """Background worker executing OpenFOAM CHT via cfd/run_openfoam.py."""
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return
        job["status"] = "running"
        job["started_at"] = _utc_now_iso()

    try:
        result = run_case(config, run_dir)
        kpis = {
            "R_th_C_W": result.get("R_th_C_W"),
            "dP_Pa": result.get("dP_Pa"),
            "T_max_K": result.get("T_max_K"),
            "converged": bool(result.get("converged", False)),
            "runtime_s": result.get("runtime_s"),
        }
        with _JOBS_LOCK:
            job = JOBS[job_id]
            job["kpis"] = kpis
            job["finished_at"] = _utc_now_iso()
            if kpis["converged"]:
                job["status"] = "done"
            else:
                job["status"] = "failed"
                job["error"] = "OpenFOAM simulation did not converge."
    except Exception as exc:
        with _JOBS_LOCK:
            job = JOBS[job_id]
            job["status"] = "failed"
            job["error"] = str(exc)
            job["finished_at"] = _utc_now_iso()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Warm surrogate artifact cache on startup when available.
    _is_model_loaded()
    yield


app = FastAPI(
    title="Heatsink CHT Surrogate & Optimizer API",
    version="0.1.0",
    description="Sub-second GP surrogate prediction, multi-objective design optimization, and OpenFOAM CHT verification.",
    lifespan=lifespan,
)

CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Return service health and whether trained surrogate artifacts are loaded."""
    return HealthResponse(status="ok", model_loaded=_is_model_loaded())


@app.post("/predict", response_model=PredictResponse)
def predict(config: HeatsinkConfig) -> PredictResponse:
    """Predict R_th_C_W and dP_Pa with ±2σ uncertainty bounds for a HeatsinkConfig."""
    try:
        preds = predict_design(config)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return PredictResponse(
        R_th_C_W=TargetPrediction(**preds["R_th_C_W"]),
        dP_Pa=TargetPrediction(**preds["dP_Pa"]),
    )


@app.post("/optimize", response_model=OptimizeResponse)
def optimize(req: OptimizeRequest | None = None) -> OptimizeResponse:
    """Sample valid designs and return top Pareto-weighted candidates from the GP surrogate."""
    payload = req if req is not None else OptimizeRequest()
    try:
        result = optimize_designs(
            n_candidates=payload.n_candidates,
            top_k=payload.top_k,
            thermal_weight=payload.thermal_weight,
            lock_fan_offset=payload.lock_fan_offset,
            lock_velocity=payload.lock_velocity,
            seed=payload.seed,
            verify=False,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return OptimizeResponse(
        n_evaluated=result.n_evaluated,
        thermal_weight=result.thermal_weight,
        locked_params=result.locked_params,
        transforms=result.transforms,
        candidates=[
            OptimizeCandidateResponse(
                rank=c.rank,
                config=c.config,
                num_fins=c.config.num_fins,
                score=c.score,
                R_th_C_W=IntervalPrediction(
                    mean=c.rth_mean,
                    lower_2sigma=c.rth_lower_2sigma,
                    upper_2sigma=c.rth_upper_2sigma,
                ),
                dP_Pa=IntervalPrediction(
                    mean=c.dp_mean,
                    lower_2sigma=c.dp_lower_2sigma,
                    upper_2sigma=c.dp_upper_2sigma,
                ),
            )
            for c in result.candidates
        ],
    )


@app.post("/simulate", response_model=SimulateResponse, status_code=202)
def simulate(config: HeatsinkConfig, background_tasks: BackgroundTasks) -> SimulateResponse:
    """Queue an OpenFOAM CHT simulation job in the background and return its job_id."""
    job_id = str(uuid.uuid4())
    run_dir = API_JOBS_DIR / job_id

    with _JOBS_LOCK:
        JOBS[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "config": config.model_dump(),
            "run_dir": str(run_dir),
            "created_at": _utc_now_iso(),
            "started_at": None,
            "finished_at": None,
            "kpis": None,
            "error": None,
        }

    background_tasks.add_task(_run_simulation_job, job_id, config, run_dir)
    return SimulateResponse(job_id=job_id)


@app.get("/jobs/{job_id}", response_model=JobStatusResponse)
def get_job(job_id: str) -> JobStatusResponse:
    """Retrieve status and parsed KPIs for a background OpenFOAM simulation job."""
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id!r} not found.")
        snapshot = dict(job)
    return JobStatusResponse(**snapshot)
