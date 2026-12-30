import os
from pathlib import Path
from celery import Celery
from api.database import SessionLocal
from api.models import JobRecord
from workers.cad_mesher.geometry import generate_heatsink_step
from workers.cad_mesher.mesher import mesh_step_file

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
ARTIFACT_ROOT = Path(os.getenv("ARTIFACT_ROOT", "/artifacts"))

celery_app = Celery("simosim_mesher", broker=REDIS_URL, backend=REDIS_URL)


@celery_app.task(name="generate_and_mesh_heatsink")
def generate_and_mesh_heatsink(
    job_id: str,
    case_id: str,
    params: dict,
    min_size: float = 0.5,
    max_size: float = 2.0,
):
    db = SessionLocal()
    try:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if not job:
            return {"error": f"Job {job_id} not found"}

        job.status = "running"
        db.commit()

        job_dir = ARTIFACT_ROOT / case_id / job_id
        cad_result = generate_heatsink_step(output_dir=job_dir, **params)
        mesh_result = mesh_step_file(
            step_path=Path(cad_result["step_path"]),
            output_dir=job_dir,
            min_size=min_size,
            max_size=max_size,
        )

        if not mesh_result["report"]["passed_quality_gate"]:
            job.status = "failed"
            job.error_message = "Mesh failed quality gate (negative or zero elements)."
        else:
            job.status = "completed"
        job.artifact_uri = f"file://{job_dir}"
        db.commit()

        return {
            "status": job.status,
            "face_count": cad_result["face_count"],
            "mesh_report": mesh_result["report"],
        }
    except Exception as exc:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if job:
            job.status = "failed"
            job.error_message = str(exc)
            db.commit()
        raise
    finally:
        db.close()
