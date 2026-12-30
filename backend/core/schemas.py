"""Canonical Pydantic v2 schemas for the FreeCAD multi-agent system."""

from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class BoundingBox(BaseModel):
    """Axis-aligned 3D bounding box in project units."""

    model_config = ConfigDict(validate_assignment=True)

    min: list[float]
    max: list[float]
    size: list[float]

    @field_validator("min", "max", "size")
    @classmethod
    def _validate_vec3(cls, value: list[float]) -> list[float]:
        if len(value) != 3:
            raise ValueError("BoundingBox vectors must have exactly 3 float components.")
        return [float(v) for v in value]


class PartSpec(BaseModel):
    """Parametric CAD part specification."""

    model_config = ConfigDict(validate_assignment=True)

    schema_version: str = Field(default="1.0")
    job_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    units: Literal["mm", "cm", "m", "in"] = "mm"
    description: str
    params: dict[str, Any] = Field(default_factory=dict)
    exports: list[str] = Field(default_factory=lambda: ["step", "stl", "glb", "fcstd"])
    constraints: dict[str, Any] = Field(default_factory=dict)


class MeshSpec(BaseModel):
    """FEM / CFD surface or volume meshing specification."""

    model_config = ConfigDict(validate_assignment=True)

    mesh_size_mm: float = Field(default=5.0, gt=0.0)
    algorithm: Literal["gmsh", "netgen", "mefisto", "standard"] = "gmsh"
    element_order: Literal["first", "second"] = "second"
    patch_groups: dict[str, Any] = Field(default_factory=dict)


class SimSpec(BaseModel):
    """Simulation setup specification for structural, modal, or thermal analysis."""

    model_config = ConfigDict(validate_assignment=True)

    analysis_type: Literal["static", "modal", "thermal"] = "static"
    material: dict[str, Any] = Field(
        default_factory=lambda: {
            "name": "Steel-Generic",
            "youngs_modulus_mpa": 210000.0,
            "poisson_ratio": 0.3,
            "density_kg_m3": 7850.0,
        }
    )
    loads: list[dict[str, Any]] = Field(default_factory=list)
    fixtures: list[dict[str, Any]] = Field(default_factory=list)
    mesh: MeshSpec = Field(default_factory=MeshSpec)


class CamExportSpec(BaseModel):
    """CAD/CAM export and technical drawing specification."""

    model_config = ConfigDict(validate_assignment=True)

    exports: list[str] = Field(default_factory=lambda: ["step", "stl", "glb"])
    generate_drawing: bool = False
    drawing_views: list[str] = Field(
        default_factory=lambda: ["front", "top", "right", "iso"]
    )
    cam_post_processor: str | None = None


class ArtifactRef(BaseModel):
    """Content-addressed reference to a generated artifact on disk."""

    model_config = ConfigDict(validate_assignment=True)

    kind: str
    path: str
    run_id: str
    sha256: str = ""
    size_bytes: int = Field(default=0, ge=0)


class RunManifest(BaseModel):
    """Structured execution manifest emitted after a FreeCAD run."""

    model_config = ConfigDict(validate_assignment=True)

    run_id: str
    run_dir: str
    status: Literal["ok", "error", "timeout"]
    backend: Literal["mcp", "flatpak_headless"]
    bbox: BoundingBox | None = None
    exported: dict[str, str] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    stderr: str = ""
    returncode: int = 0
    timed_out: bool = False
    live_llm_used: bool = False
    llm_provider: str = ""
    llm_model: str = ""
    fallback_reason: str = ""


class TaskItem(BaseModel):
    """Individual task entry in the supervisor execution plan."""

    model_config = ConfigDict(validate_assignment=True)

    id: str
    agent: str
    description: str
    status: Literal["pending", "in_progress", "done", "failed", "skipped"] = "pending"
    depends_on: list[str] = Field(default_factory=list)


class VerificationReport(BaseModel):
    """Geometry and artifact verification report."""

    model_config = ConfigDict(validate_assignment=True)

    passed: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    checks: dict[str, bool] = Field(default_factory=dict)
