import os
from pathlib import Path
from celery import Celery
from api.database import SessionLocal
from api.models import JobRecord
from workers.solver_fea.benchmarks import run_cantilever_benchmark, run_fin_conduction_benchmark
from workers.solver_fea.heatsink_thermal import run_heatsink_thermal_solve




REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
ARTIFACT_ROOT = Path(os.getenv("ARTIFACT_ROOT", "/artifacts"))

celery_app = Celery("simosim_solver_fea", broker=REDIS_URL, backend=REDIS_URL)


@celery_app.task(name="run_fea_benchmark")
def run_fea_benchmark(job_id: str, case_id: str, benchmark: str, params: dict):
    db = SessionLocal()
    try:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if not job:
            return {"error": f"Job {job_id} not found"}

        job.status = "running"
        db.commit()

        job_dir = ARTIFACT_ROOT / case_id / job_id
        if benchmark == "cantilever_beam":
            metrics = run_cantilever_benchmark(job_dir, params)
        elif benchmark == "fin_conduction":
            metrics = run_fin_conduction_benchmark(job_dir, params)
        elif benchmark == "heatsink_thermal":
            metrics = run_heatsink_thermal_solve(job_dir, ARTIFACT_ROOT / case_id, params)
        else:
            raise ValueError(f"Unsupported FEA benchmark: {benchmark}")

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