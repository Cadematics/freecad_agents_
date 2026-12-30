"""Core configuration and canonical Pydantic schemas."""

from backend.core.config import Settings, get_settings, settings
from backend.core.schemas import (
    ArtifactRef,
    BoundingBox,
    CamExportSpec,
    MeshSpec,
    PartSpec,
    RunManifest,
    SimSpec,
    TaskItem,
    VerificationReport,
)

__all__ = [
    "ArtifactRef",
    "BoundingBox",
    "CamExportSpec",
    "MeshSpec",
    "PartSpec",
    "RunManifest",
    "Settings",
    "SimSpec",
    "TaskItem",
    "VerificationReport",
    "get_settings",
    "settings",
]
