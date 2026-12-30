import os
from pathlib import Path
from celery import Celery
from api.database import SessionLocal
from api.models import JobRecord
from workers.solver_cfd.benchmarks import run_poiseuille_benchmark
from workers.solver_cfd.wind_tunnel_empty import run_empty_wind_tunnel
from workers.solver_cfd.wind_tunnel_sphere import (
    run_sphere_wind_tunnel,
    run_sphere_wind_tunnel_mesh,
)



REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
ARTIFACT_ROOT = Path(os.getenv("ARTIFACT_ROOT", "/artifacts"))

celery_app = Celery("simosim_solver_cfd", broker=REDIS_URL, backend=REDIS_URL)


@celery_app.task(name="run_cfd_benchmark")
def run_cfd_benchmark(job_id: str, case_id: str, benchmark: str, params: dict):
    db = SessionLocal()
    try:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if not job:
            return {"error": f"Job {job_id} not found"}

        job.status = "running"
        db.commit()

        job_dir = ARTIFACT_ROOT / case_id / job_id          
        if benchmark == "poiseuille_channel":
            metrics = run_poiseuille_benchmark(job_dir, params or {})
        elif benchmark == "wind_tunnel_empty":
            metrics = run_empty_wind_tunnel(job_dir, params or {})
        elif benchmark == "wind_tunnel_sphere":
            metrics = run_sphere_wind_tunnel(job_dir, params or {})
        else:
            raise ValueError(f"Unsupported CFD benchmark: {benchmark}")

        job.status = "completed" if metrics["passed_verification"] else "failed"
        job.artifact_uri = f"file://{job_dir}"
        db.commit()
        return {"status": job.status, "metrics": metrics}
    except Exception as exc:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if job:
            job.status = "failed"
            job.error_message = str(exc)
            db.commit()
        raise
    finally:
        db.close()


@celery_app.task(name="mesh_wind_tunnel_sphere")
def mesh_wind_tunnel_sphere(job_id: str, case_id: str, params: dict):
    db = SessionLocal()
    try:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if not job:
            return {"error": f"Job {job_id} not found"}

        job.status = "running"
        db.commit()

        job_dir = ARTIFACT_ROOT / case_id / job_id
        metrics = run_sphere_wind_tunnel_mesh(job_dir, params or {})

        job.status = "completed" if metrics["passed_verification"] else "failed"
        job.artifact_uri = f"file://{job_dir}"
        db.commit()
        return {"status": job.status, "metrics": metrics}
    except Exception as exc:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if job:
            job.status = "failed"
            job.error_message = str(exc)
            db.commit()
        raise
    finally:
        db.close()