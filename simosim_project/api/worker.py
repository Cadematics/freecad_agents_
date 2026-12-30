import json
import os
import time
from pathlib import Path
from celery import Celery
from api.database import SessionLocal
from api.models import JobRecord

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
ARTIFACT_ROOT = Path(os.getenv("ARTIFACT_ROOT", "/artifacts"))

celery_app = Celery("simosim_worker", broker=REDIS_URL, backend=REDIS_URL)


@celery_app.task(name="run_dummy_simulation")
def run_dummy_simulation(job_id: str, case_id: str, physics_type: str):
    db = SessionLocal()
    try:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if not job:
            return {"error": f"Job {job_id} not found"}

        # Transition: queued -> running
        job.status = "running"
        db.commit()

        # Simulate short solver execution
        time.sleep(2)

        # Write a test artifact to the shared volume
        job_dir = ARTIFACT_ROOT / case_id / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        artifact_path = job_dir / "metrics.json"
        payload = {
            "job_id": job_id,
            "case_id": case_id,
            "physics_type": physics_type,
            "converged": True,
            "dummy_residual": 1.2e-6,
        }
        artifact_path.write_text(json.dumps(payload, indent=2))

        # Transition: running -> completed
        job.status = "completed"
        job.artifact_uri = f"file://{artifact_path}"
        db.commit()
        return {"status": "completed", "artifact_uri": job.artifact_uri}

    except Exception as exc:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if job:
            job.status = "failed"
            job.error_message = str(exc)
            db.commit()
        raise
    finally:
        db.close()