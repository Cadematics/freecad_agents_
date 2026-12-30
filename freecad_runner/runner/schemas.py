from __future__ import annotations

from pathlib import Path
from typing import Any, Literal
from pydantic import BaseModel, Field


class PartSpec(BaseModel):
    schema_version: str = "1.0"
    job_id: str
    units: Literal["mm", "m", "in"] = "mm"
    params: dict[str, float | int | str | bool] = Field(default_factory=dict)
    exports: list[Literal["fcstd", "step", "stl", "glb", "obj", "dxf", "pdf"]] = Field(
        default_factory=lambda: ["fcstd", "step", "stl"]
    )


class BoundingBox(BaseModel):
    min: list[float]
    max: list[float]
    size: list[float]


class ArtifactRef(BaseModel):
    kind: str
    path: str
    run_id: str


class RunManifest(BaseModel):
    run_id: str
    run_dir: str
    status: Literal["ok", "error", "timeout"]
    bbox: BoundingBox | None = None
    exported: dict[str, str] = Field(default_factory=dict)
    stderr: str = ""
    returncode: int = -1
    timed_out: bool = False

    @classmethod
    def from_file(cls, path: Path) -> "RunManifest":
        return cls.model_validate_json(path.read_text(encoding="utf-8"))
