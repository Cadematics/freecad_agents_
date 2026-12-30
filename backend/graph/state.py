"""LangGraph orchestrator state schema."""

from __future__ import annotations

from typing import Annotated, Any

from langgraph.graph.message import add_messages
from pydantic import BaseModel, ConfigDict, Field

from backend.core.schemas import (
    ArtifactRef,
    CamExportSpec,
    MeshSpec,
    PartSpec,
    RunManifest,
    SimSpec,
    TaskItem,
    VerificationReport,
)


class CADOrchestratorState(BaseModel):
    """Canonical state passed between nodes in the FreeCAD multi-agent graph."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    messages: Annotated[list[Any], add_messages] = Field(default_factory=list)
    user_prompt: str = ""
    thread_id: str = ""
    plan: list[TaskItem] = Field(default_factory=list)
    active_spec: PartSpec | None = None
    mesh_spec: MeshSpec | None = None
    sim_spec: SimSpec | None = None
    cam_spec: CamExportSpec | None = None
    current_script: str = ""
    script_path: str = ""
    latest_manifest: RunManifest | None = None
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    verification: VerificationReport | None = None
    validation_errors: list[str] = Field(default_factory=list)
    retry_count: int = 0
    max_retries: int = 3
    next_route: str = ""
    approval_required: bool = False
    approval_reason: str = ""
    live_llm_used: bool = False
    llm_provider: str = ""
    llm_model: str = ""
    fallback_reason: str = ""
