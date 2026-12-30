from __future__ import annotations

from typing import Annotated, Literal
from pydantic import BaseModel, Field
from langgraph.graph.message import add_messages

from runner.schemas import ArtifactRef, PartSpec, RunManifest


class TaskItem(BaseModel):
    id: str
    agent: Literal["cad_builder", "mesh_prep", "simulation", "cam_export", "verifier"]
    description: str
    status: Literal["pending", "running", "done", "failed"] = "pending"


class CADOrchestratorState(BaseModel):
    messages: Annotated[list, add_messages] = Field(default_factory=list)
    plan: list[TaskItem] = Field(default_factory=list)
    active_spec: PartSpec | None = None
    script_path: str = "scripts/sample_bracket.py"
    latest_manifest: RunManifest | None = None
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)
    retry_count: int = 0
    max_retries: int = 3
    next_route: str = "cad_builder"
