"""LangGraph SQLite checkpointer with strict msgpack allowlisting."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver

from backend.core.config import settings

ALLOWED_MSGPACK_MODULES: list[tuple[str, str]] = [
    ("backend.core.schemas", "BoundingBox"),
    ("backend.core.schemas", "PartSpec"),
    ("backend.core.schemas", "MeshSpec"),
    ("backend.core.schemas", "SimSpec"),
    ("backend.core.schemas", "CamExportSpec"),
    ("backend.core.schemas", "ArtifactRef"),
    ("backend.core.schemas", "RunManifest"),
    ("backend.core.schemas", "TaskItem"),
    ("backend.core.schemas", "VerificationReport"),
    ("backend.graph.state", "CADOrchestratorState"),
]


def build_msgpack_serializer() -> JsonPlusSerializer:
    """Create a JsonPlusSerializer explicitly allowlisting all project Pydantic models."""
    return JsonPlusSerializer(allowed_msgpack_modules=ALLOWED_MSGPACK_MODULES)


def build_sqlite_checkpointer(db_path: Path | str | None = None) -> SqliteSaver:
    """Build a thread-safe SqliteSaver configured for LANGGRAPH_STRICT_MSGPACK=true."""
    target_path = Path(db_path) if db_path is not None else settings.CHECKPOINT_DB
    target_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target_path), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    saver = SqliteSaver(conn=conn, serde=build_msgpack_serializer())
    saver.setup()
    return saver
