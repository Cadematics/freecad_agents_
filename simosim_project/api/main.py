import os
from pathlib import Path
import redis as redis_lib
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import text
from api.database import Base, engine, get_db
from api.models import CaseRecord, JobRecord
from api.schemas import CaseSpec
from api.worker import run_dummy_simulation
from api.worker import celery_app
from fastapi.middleware.cors import CORSMiddleware





REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
ARTIFACT_ROOT = Path(os.getenv("ARTIFACT_ROOT", "/artifacts")).resolve()

Base.metadata.create_all(bind=engine)

app = FastAPI(title="simosim_project Control Plane", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    r = redis_lib.from_url(REDIS_URL, socket_connect_timeout=2)
    r.ping()
    return {"status": "ok", "database": "connected", "redis": "connected"}


@app.post("/cases", status_code=status.HTTP_201_CREATED)
def create_case(spec: CaseSpec, db: Session = Depends(get_db)):
    case = CaseRecord(
        name=spec.name,
        physics_type=spec.physics_type.value,
        spec_json=spec.model_dump(mode="json"),
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return {
        "id": case.id,
        "name": case.name,
        "physics_type": case.physics_type,
        "spec": case.spec_json,
    }


@app.get("/cases/{case_id}")
def get_case(case_id: str, db: Session = Depends(get_db)):
    case = db.query(CaseRecord).filter(CaseRecord.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    return {
        "id": case.id,
        "name": case.name,
        "physics_type": case.physics_type,
        "spec": case.spec_json,
    }


@app.post("/cases/{case_id}/jobs", status_code=status.HTTP_202_ACCEPTED)
def submit_job(case_id: str, db: Session = Depends(get_db)):
    case = db.query(CaseRecord).filter(CaseRecord.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    job = JobRecord(case_id=case.id, status="queued")
    db.add(job)
    db.commit()
    db.refresh(job)

    run_dummy_simulation.delay(job.id, case.id, case.physics_type)
    return {"job_id": job.id, "case_id": case.id, "status": job.status}


@app.get("/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": job.id,
        "case_id": job.case_id,
        "status": job.status,
        "artifact_uri": job.artifact_uri,
        "error_message": job.error_message,
        "updated_at": job.updated_at,
    }


@app.get("/jobs/{job_id}/artifacts/{filename}")
def download_artifact(job_id: str, filename: str, db: Session = Depends(get_db)):
    job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    expected_dir = (ARTIFACT_ROOT / job.case_id / job.id).resolve()
    target = (expected_dir / filename).resolve()
    if expected_dir not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Artifact not found")

    return FileResponse(path=target, filename=filename)

@app.get("/cases/{case_id}/faces")
def get_case_faces(case_id: str):
    """Return the latest faces.json manifest for a case so the 3D UI uses exact CAD Face IDs."""
    case_dir = (ARTIFACT_ROOT / case_id).resolve()
    candidates = sorted(
        case_dir.glob("*/faces.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise HTTPException(status_code=404, detail="faces.json not found for this case")
    return FileResponse(path=candidates[0], media_type="application/json")


@app.post("/cases/{case_id}/mesh", status_code=status.HTTP_202_ACCEPTED)
def submit_mesh_job(case_id: str, params: dict = None, db: Session = Depends(get_db)):
    case = db.query(CaseRecord).filter(CaseRecord.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    job = JobRecord(case_id=case.id, status="queued")
    db.add(job)
    db.commit()
    db.refresh(job)

    mesh_cfg = case.spec_json.get("mesh", {})
    min_size = mesh_cfg.get("min_element_size") or 0.5
    max_size = mesh_cfg.get("max_element_size") or 2.0

    celery_app.send_task(
        "generate_and_mesh_heatsink",
        args=[job.id, case.id, params or {}, min_size, max_size],
        queue="cad_mesh",
    )
    return {"job_id": job.id, "case_id": case.id, "status": job.status}


@app.post("/cases/{case_id}/mesh/wind_tunnel_sphere", status_code=status.HTTP_202_ACCEPTED)
def submit_wind_tunnel_sphere_mesh(
    case_id: str, params: dict = None, db: Session = Depends(get_db)
):
    case = db.query(CaseRecord).filter(CaseRecord.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    job = JobRecord(case_id=case.id, status="queued")
    db.add(job)
    db.commit()
    db.refresh(job)

    celery_app.send_task(
        "mesh_wind_tunnel_sphere",
        args=[job.id, case.id, params or {}],
        queue="solve_cfd",
    )
    return {
        "job_id": job.id,
        "case_id": case.id,
        "benchmark": "wind_tunnel_sphere_mesh",
        "status": job.status,
    }






@app.post("/cases/{case_id}/solve/{benchmark}", status_code=status.HTTP_202_ACCEPTED)
def submit_solver_benchmark(
    case_id: str, benchmark: str, params: dict = None, db: Session = Depends(get_db)
):
    case = db.query(CaseRecord).filter(CaseRecord.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    if benchmark in ("cantilever_beam", "fin_conduction", "heatsink_thermal"):
        queue, task_name = "solve_fea", "run_fea_benchmark"
    elif benchmark in ("poiseuille_channel", "wind_tunnel_empty", "wind_tunnel_sphere"):
        queue, task_name = "solve_cfd", "run_cfd_benchmark"
    else:
        raise HTTPException(status_code=400, detail=f"Unknown benchmark: {benchmark}")

    job = JobRecord(case_id=case.id, status="queued")
    db.add(job)
    db.commit()
    db.refresh(job)

    celery_app.send_task(
        task_name,
        args=[job.id, case.id, benchmark, params or {}],
        queue=queue,
    )
    return {"job_id": job.id, "case_id": case.id, "benchmark": benchmark, "status": job.status}