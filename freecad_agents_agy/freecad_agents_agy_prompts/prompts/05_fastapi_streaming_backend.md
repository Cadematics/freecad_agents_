# Prompt 05 — FastAPI Backend with SSE Streaming & Artifact Serving

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

## Goal
Expose the LangGraph orchestrator over HTTP + Server-Sent Events (SSE) so the React workbench can submit prompts, stream live node/agent progress, inspect checkpoints, approve gates, and download/preview 3D artifacts.

## Requirements
Create `backend/api/main.py` (with CORS enabled for local Vite dev server `http://localhost:5173`):
1. `GET /api/health` — Returns API status, FreeCAD MCP (`127.0.0.1:9875`) reachability, and active `LLM_MODE`.
2. `POST /api/runs` — Accepts `{thread_id?, prompt, prefer_mcp?, max_retries?}`, executes the graph asynchronously or streams events via SSE (`POST /api/runs/stream` using `EventSourceResponse` / `StreamingResponse`).
   - Stream structured JSON events: `node_start`, `node_end`, `plan_updated`, `artifact_created`, `verification_result`, `approval_required`, `run_completed`, `run_error`.
3. `GET /api/threads/{thread_id}` — Returns latest checkpointed state (`plan`, `active_spec`, `latest_manifest`, `artifacts`, `validation_errors`, `retry_count`).
4. `POST /api/threads/{thread_id}/approve` — Resumes a paused `interrupt()` run with `{approved: bool, note?: str}`.
5. `GET /api/artifacts/{run_id}/{filename}` — Safely serves `.FCStd`, `.step`, `.stl`, `.glb`, `.obj`, `.pdf`, `.dxf` from `runs/<run_id>/artifacts/` (prevent path traversal).
6. `GET /api/memory/conventions` & `PUT /api/memory/conventions` — Read/update durable project conventions (units, tolerances, materials).
7. `GET /api/memory/lessons` — List recent recorded failure lessons.
