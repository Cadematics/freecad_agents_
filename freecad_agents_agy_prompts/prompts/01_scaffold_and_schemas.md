# Prompt 01 — Project Scaffold & Canonical Schemas

You are working inside:
`/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`

## Goal
Create the modular repository layout and lock down all canonical Pydantic v2 schemas and LangGraph state models before wiring MCP or LLMs.

## Requirements
1. Create the directory structure:
   - `backend/core/` (`config.py`, `schemas.py`)
   - `backend/mcp_bridge/` (`__init__.py`)
   - `backend/memory/` (`__init__.py`)
   - `backend/graph/` (`__init__.py`, `state.py`)
   - `backend/api/` (`__init__.py`)
   - `frontend/` (placeholder README for Phase 06)
   - `runs/` (gitignored artifact/checkpoint directory)
   - `tests/`
   - `examples/`
2. In `backend/core/config.py`, define settings using `pydantic-settings` (with sensible defaults):
   - `FREECAD_MCP_HOST`: `"127.0.0.1"`
   - `FREECAD_MCP_PORT`: `9875`
   - `FREECAD_MCP_TIMEOUT_S`: `60`
   - `FREECAD_FLATPAK_APP_ID`: `"org.freecad.FreeCAD"`
   - `RUNS_ROOT`: `Path("runs")`
   - `CHECKPOINT_DB`: `Path("runs/checkpoints.sqlite")`
   - `MEMORY_DB`: `Path("runs/memory.sqlite")`
   - `DEFAULT_MAX_RETRIES`: `3`
3. In `backend/core/schemas.py`, define strict Pydantic v2 models:
   - `BoundingBox` (`min: list[float]`, `max: list[float]`, `size: list[float]`)
   - `PartSpec` (`schema_version`, `job_id`, `units`, `description`, `params`, `exports`, `constraints`)
   - `MeshSpec` (`mesh_size_mm`, `algorithm`, `element_order`, `patch_groups`)
   - `SimSpec` (`analysis_type`: static/modal/thermal, `material`, `loads`, `fixtures`, `mesh`)
   - `CamExportSpec` (`exports`, `generate_drawing`, `drawing_views`, `cam_post_processor`)
   - `ArtifactRef` (`kind`, `path`, `run_id`, `sha256`, `size_bytes`)
   - `RunManifest` (`run_id`, `run_dir`, `status`: `ok|error|timeout`, `backend`: `mcp|flatpak_headless`, `bbox`, `exported`, `metrics`, `stderr`, `returncode`, `timed_out`)
   - `TaskItem` (`id`, `agent`, `description`, `status`, `depends_on`)
   - `VerificationReport` (`passed: bool`, `errors: list[str]`, `warnings: list[str]`, `checks: dict[str, bool]`)
4. In `backend/graph/state.py`, define `CADOrchestratorState(BaseModel)`:
   - `messages: Annotated[list, add_messages]`
   - `user_prompt: str`
   - `thread_id: str`
   - `plan: list[TaskItem]`
   - `active_spec: PartSpec | None`
   - `mesh_spec: MeshSpec | None`
   - `sim_spec: SimSpec | None`
   - `cam_spec: CamExportSpec | None`
   - `current_script: str`
   - `script_path: str`
   - `latest_manifest: RunManifest | None`
   - `artifacts: list[ArtifactRef]`
   - `verification: VerificationReport | None`
   - `validation_errors: list[str]`
   - `retry_count: int`
   - `max_retries: int`
   - `next_route: str`
   - `approval_required: bool`
   - `approval_reason: str`
5. Add a `.gitignore` covering `runs/`, `__pycache__/`, `.env`, `node_modules/`, and `dist/`.
6. Add `requirements.txt` listing core backend packages (`pydantic`, `pydantic-settings`, `langgraph`, `langgraph-checkpoint-sqlite`, `fastapi`, `uvicorn`, `sse-starlette`, `httpx`, `pytest`).

Do not call external LLMs yet. Keep everything cleanly typed and deterministic.
