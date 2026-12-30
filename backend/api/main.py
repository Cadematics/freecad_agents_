"""FastAPI backend with SSE streaming, HITL approval, memory API, and safe artifact serving."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.core.schemas import ArtifactRef
from backend.graph.llm import LLMProvider
from backend.graph.workflow import build_workflow
from backend.mcp_bridge.client import FreeCADMCPClient
from backend.memory.checkpointer import build_sqlite_checkpointer
from backend.memory.store import ProjectMemoryStore

ALLOWED_ARTIFACT_EXTENSIONS = {
    ".fcstd",
    ".step",
    ".stp",
    ".stl",
    ".glb",
    ".gltf",
    ".obj",
    ".pdf",
    ".dxf",
    ".svg",
    ".json",
    ".gcode",
    ".iges",
    ".igs",
}

MEDIA_TYPES = {
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".stl": "model/stl",
    ".obj": "text/plain",
    ".step": "application/step",
    ".stp": "application/step",
    ".fcstd": "application/octet-stream",
    ".pdf": "application/pdf",
    ".dxf": "application/dxf",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".gcode": "text/plain",
}

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class RunRequest(BaseModel):
    thread_id: str | None = None
    prompt: str = Field(..., min_length=1)
    prefer_mcp: bool = True
    max_retries: int | None = Field(default=None, ge=0, le=10)
    approval_required: bool = False


class ApprovalRequest(BaseModel):
    approved: bool
    note: str = ""


def _dump_model(obj: Any) -> Any:
    if obj is None:
        return None
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, list):
        return [_dump_model(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _dump_model(v) for k, v in obj.items()}
    return obj


def _serialize_artifact(ref: ArtifactRef | dict[str, Any]) -> dict[str, Any]:
    data = ref.model_dump(mode="json") if isinstance(ref, ArtifactRef) else dict(ref)
    filename = Path(str(data.get("path", ""))).name
    run_id = str(data.get("run_id", ""))
    data["filename"] = filename
    data["url"] = f"/api/artifacts/{run_id}/{filename}" if run_id and filename else ""
    return data


def _serialize_messages(messages: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in messages:
        if isinstance(msg, dict):
            out.append({"role": msg.get("type", msg.get("role", "assistant")), "content": str(msg.get("content", ""))})
        else:
            role = getattr(msg, "type", msg.__class__.__name__.lower())
            content = str(getattr(msg, "content", ""))
            out.append({"role": role, "content": content})
    return out


def _serialize_thread_snapshot(thread_id: str, snapshot: Any) -> dict[str, Any]:
    values = snapshot.values or {}
    interrupts = []
    if getattr(snapshot, "interrupts", None):
        for intr in snapshot.interrupts:
            interrupts.append(getattr(intr, "value", intr))

    artifacts = [_serialize_artifact(a) for a in values.get("artifacts", [])]
    return {
        "thread_id": thread_id,
        "user_prompt": values.get("user_prompt", ""),
        "plan": _dump_model(values.get("plan", [])),
        "active_spec": _dump_model(values.get("active_spec")),
        "mesh_spec": _dump_model(values.get("mesh_spec")),
        "sim_spec": _dump_model(values.get("sim_spec")),
        "cam_spec": _dump_model(values.get("cam_spec")),
        "current_script": values.get("current_script", ""),
        "script_path": values.get("script_path", ""),
        "latest_manifest": _dump_model(values.get("latest_manifest")),
        "artifacts": artifacts,
        "verification": _dump_model(values.get("verification")),
        "validation_errors": list(values.get("validation_errors", [])),
        "retry_count": int(values.get("retry_count", 0)),
        "max_retries": int(values.get("max_retries", settings.DEFAULT_MAX_RETRIES)),
        "approval_required": bool(values.get("approval_required", False)) or bool(interrupts),
        "approval_reason": str(values.get("approval_reason", "")),
        "live_llm_used": bool(values.get("live_llm_used", False)),
        "llm_provider": str(values.get("llm_provider", "")),
        "llm_model": str(values.get("llm_model", "")),
        "fallback_reason": str(values.get("fallback_reason", "")),
        "interrupted": bool(interrupts),
        "interrupts": interrupts,
        "messages": _serialize_messages(values.get("messages", [])),
    }


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    body = {"event": event, **payload}
    return f"event: {event}\ndata: {json.dumps(body, default=str)}\n\n"


def create_app(
    *,
    memory_db: Path | None = None,
    checkpoint_db: Path | None = None,
    runs_root: Path | None = None,
    llm_mode: str | None = None,
    llm_provider: LLMProvider | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application with injected or default dependencies."""
    resolved_runs_root = Path(runs_root) if runs_root is not None else settings.RUNS_ROOT
    resolved_runs_root.mkdir(parents=True, exist_ok=True)
    memory_store = ProjectMemoryStore(db_path=memory_db or settings.MEMORY_DB)
    checkpointer = build_sqlite_checkpointer(db_path=checkpoint_db or settings.CHECKPOINT_DB)
    resolved_llm = llm_provider if llm_provider is not None else LLMProvider(mode=llm_mode)
    llm_provider = resolved_llm

    workflow_cache: dict[bool, Any] = {}

    def get_workflow(prefer_mcp: bool = True) -> Any:
        if prefer_mcp not in workflow_cache:
            workflow_cache[prefer_mcp] = build_workflow(
                checkpointer=checkpointer,
                memory_store=memory_store,
                llm_provider=llm_provider,
                runs_root=resolved_runs_root,
                prefer_mcp=prefer_mcp,
            )
        return workflow_cache[prefer_mcp]

    app = FastAPI(
        title="FreeCAD Multi-Agent Orchestrator API",
        version="0.1.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.memory_store = memory_store
    app.state.checkpointer = checkpointer
    app.state.runs_root = resolved_runs_root
    app.state.llm_provider = llm_provider

    def _build_initial_input(thread_id: str, req: RunRequest) -> dict[str, Any]:
        return {
            "messages": [HumanMessage(content=req.prompt)],
            "user_prompt": req.prompt,
            "thread_id": thread_id,
            "plan": [],
            "active_spec": None,
            "mesh_spec": None,
            "sim_spec": None,
            "cam_spec": None,
            "current_script": "",
            "script_path": "",
            "latest_manifest": None,
            "artifacts": [],
            "verification": None,
            "validation_errors": [],
            "retry_count": 0,
            "max_retries": req.max_retries if req.max_retries is not None else settings.DEFAULT_MAX_RETRIES,
            "next_route": "",
            "approval_required": req.approval_required,
            "approval_reason": "",
            "live_llm_used": False,
            "llm_provider": llm_provider.provider_name,
            "llm_model": llm_provider.model_name,
            "fallback_reason": "",
        }

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        client = FreeCADMCPClient(
            host=settings.FREECAD_MCP_HOST,
            port=settings.FREECAD_MCP_PORT,
            timeout=5.0,
            retries=0,
        )
        ping_res = client.ping()
        return {
            "status": "ok",
            "mcp_reachable": bool(ping_res.get("ok")),
            "freecad_version": ping_res.get("version", ""),
            "mcp_host": settings.FREECAD_MCP_HOST,
            "mcp_port": settings.FREECAD_MCP_PORT,
            "llm_mode": llm_provider.mode,
            "llm_provider": llm_provider.provider_name,
            "llm_model": llm_provider.model_name,
            "live_llm_configured": llm_provider.is_live_configured,
            "fallback_reason": llm_provider.config_error,
            "strict_msgpack": os.getenv("LANGGRAPH_STRICT_MSGPACK", "false").lower() in ("1", "true", "yes"),
        }

    @app.post("/api/runs")
    def create_run(req: RunRequest) -> dict[str, Any]:
        thread_id = req.thread_id or f"thread-{uuid4().hex[:10]}"
        wf = get_workflow(prefer_mcp=req.prefer_mcp)
        config = {"configurable": {"thread_id": thread_id}}
        wf.invoke(_build_initial_input(thread_id, req), config=config)
        snapshot = wf.get_state(config)
        return _serialize_thread_snapshot(thread_id, snapshot)

    @app.post("/api/runs/stream")
    def stream_run(req: RunRequest) -> StreamingResponse:
        thread_id = req.thread_id or f"thread-{uuid4().hex[:10]}"
        wf = get_workflow(prefer_mcp=req.prefer_mcp)
        config = {"configurable": {"thread_id": thread_id}}
        initial_input = _build_initial_input(thread_id, req)

        def event_generator() -> Iterator[str]:
            seen_artifacts: set[tuple[str, str, str]] = set()
            emitted_approval = False
            try:
                for mode, payload in wf.stream(
                    initial_input,
                    config=config,
                    stream_mode=["debug", "updates"],
                ):
                    if mode == "debug" and isinstance(payload, dict):
                        if payload.get("type") == "task":
                            node_name = payload.get("payload", {}).get("name")
                            if node_name:
                                yield _format_sse(
                                    "node_start",
                                    {"thread_id": thread_id, "node": node_name},
                                )
                    elif mode == "updates" and isinstance(payload, dict):
                        for node_name, delta in payload.items():
                            if node_name == "__interrupt__":
                                emitted_approval = True
                                intr_vals = [
                                    getattr(item, "value", item) for item in (delta if isinstance(delta, (list, tuple)) else [delta])
                                ]
                                yield _format_sse(
                                    "approval_required",
                                    {"thread_id": thread_id, "interrupts": intr_vals},
                                )
                                continue

                            if not isinstance(delta, dict):
                                continue

                            msgs = _serialize_messages(delta.get("messages", []))
                            summary = msgs[-1]["content"] if msgs else ""
                            node_end_payload: dict[str, Any] = {
                                "thread_id": thread_id,
                                "node": node_name,
                                "summary": summary,
                            }
                            for meta_key in ("live_llm_used", "llm_provider", "llm_model", "fallback_reason"):
                                if meta_key in delta:
                                    node_end_payload[meta_key] = delta[meta_key]
                            yield _format_sse("node_end", node_end_payload)

                            if delta.get("fallback_reason"):
                                yield _format_sse(
                                    "llm_warning",
                                    {
                                        "thread_id": thread_id,
                                        "node": node_name,
                                        "llm_fallback": True,
                                        "live_llm_used": bool(delta.get("live_llm_used", False)),
                                        "llm_provider": str(delta.get("llm_provider", llm_provider.provider_name)),
                                        "llm_model": str(delta.get("llm_model", llm_provider.model_name)),
                                        "fallback_reason": str(delta["fallback_reason"]),
                                    },
                                )

                            if "plan" in delta and delta["plan"] is not None:
                                yield _format_sse(
                                    "plan_updated",
                                    {
                                        "thread_id": thread_id,
                                        "plan": _dump_model(delta["plan"]),
                                    },
                                )

                            if "artifacts" in delta and delta["artifacts"]:
                                for ref in delta["artifacts"]:
                                    ser = _serialize_artifact(ref)
                                    key = (ser["run_id"], ser["kind"], ser["path"])
                                    if key not in seen_artifacts:
                                        seen_artifacts.add(key)
                                        yield _format_sse(
                                            "artifact_created",
                                            {"thread_id": thread_id, "artifact": ser},
                                        )

                            if "verification" in delta and delta["verification"] is not None:
                                yield _format_sse(
                                    "verification_result",
                                    {
                                        "thread_id": thread_id,
                                        "verification": _dump_model(delta["verification"]),
                                    },
                                )

                snapshot = wf.get_state(config)
                final_payload = _serialize_thread_snapshot(thread_id, snapshot)
                if final_payload["interrupted"] and not emitted_approval:
                    yield _format_sse(
                        "approval_required",
                        {
                            "thread_id": thread_id,
                            "interrupts": final_payload["interrupts"],
                        },
                    )

                yield _format_sse(
                    "run_completed",
                    {
                        "thread_id": thread_id,
                        "status": "awaiting_approval" if final_payload["interrupted"] else "completed",
                        "live_llm_used": final_payload["live_llm_used"],
                        "llm_provider": final_payload["llm_provider"],
                        "llm_model": final_payload["llm_model"],
                        "fallback_reason": final_payload["fallback_reason"],
                        "state": final_payload,
                    },
                )
            except Exception as exc:
                yield _format_sse(
                    "run_error",
                    {"thread_id": thread_id, "error": str(exc)},
                )

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/threads/{thread_id}")
    def get_thread(thread_id: str) -> dict[str, Any]:
        wf = get_workflow(prefer_mcp=True)
        snapshot = wf.get_state({"configurable": {"thread_id": thread_id}})
        if not snapshot or not snapshot.values:
            raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found.")
        return _serialize_thread_snapshot(thread_id, snapshot)

    @app.post("/api/threads/{thread_id}/approve")
    def approve_thread(thread_id: str, req: ApprovalRequest) -> dict[str, Any]:
        wf = get_workflow(prefer_mcp=True)
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = wf.get_state(config)
        if not snapshot or not snapshot.values:
            raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found.")
        wf.invoke(
            Command(resume={"approved": req.approved, "note": req.note}),
            config=config,
        )
        updated = wf.get_state(config)
        return _serialize_thread_snapshot(thread_id, updated)

    @app.get("/api/artifacts/{run_id}/{filename:path}")
    def get_artifact(run_id: str, filename: str) -> FileResponse:
        if not SAFE_ID_RE.match(run_id) or ".." in run_id:
            raise HTTPException(status_code=400, detail="Invalid run_id.")
        if (
            not filename
            or ".." in filename
            or "/" in filename
            or "\\" in filename
            or "\x00" in filename
            or Path(filename).name != filename
        ):
            raise HTTPException(status_code=400, detail="Invalid artifact filename.")

        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_ARTIFACT_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"Unsupported artifact extension: {ext}")

        artifacts_dir = (resolved_runs_root / run_id / "artifacts").resolve()
        target = (artifacts_dir / filename).resolve()
        if not target.is_relative_to(artifacts_dir):
            raise HTTPException(status_code=400, detail="Path traversal blocked.")
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail="Artifact not found.")

        media_type = MEDIA_TYPES.get(ext, "application/octet-stream")
        return FileResponse(path=str(target), media_type=media_type, filename=filename)

    @app.get("/api/memory/conventions")
    def get_conventions() -> dict[str, Any]:
        return {"conventions": memory_store.get_conventions()}

    @app.put("/api/memory/conventions")
    def update_conventions(payload: dict[str, Any]) -> dict[str, Any]:
        items = payload.get("conventions", payload)
        if not isinstance(items, dict):
            raise HTTPException(status_code=400, detail="Conventions payload must be a JSON object.")
        for key, value in items.items():
            memory_store.set_convention(str(key), value)
        return {"conventions": memory_store.get_conventions()}

    @app.get("/api/memory/lessons")
    def list_lessons(
        query: str = Query(default=""),
        agent: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=200),
    ) -> dict[str, Any]:
        return {"lessons": memory_store.search_lessons(query=query, agent=agent, limit=limit)}

    return app


app = create_app()
