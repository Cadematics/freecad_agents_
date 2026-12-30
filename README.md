<<<<<<< HEAD
# two-way_coupled_Fluid-Structure_Interaction
=======
# FreeCAD Multi-Agent Orchestration Workbench

A full-stack multi-agent CAD / Mesh / FEM / CAM orchestration platform built with **LangGraph**, **FastAPI (SSE)**, **React + Three.js (R3F)**, and **FreeCAD 1.1.4** (live MCP XML-RPC bridge with isolated Flatpak headless fallback).

## Architecture

```mermaid
flowchart LR
    UI["React + R3F Workbench (:5173)"] -->|"SSE / REST"| API["FastAPI Backend (:8000)"]
    API --> LG["LangGraph 7-Agent Supervisor"]
    LG --> Agents["Planner -> CAD Builder / Mesh Prep / Simulation (HITL) / CAM Export -> Verifier <-> Repair"]
    Agents --> Guard["AST Security & FreeCAD Static Guard"]
    Guard -->|"Primary (XML-RPC :9875)"| MCP["Live FreeCAD 1.1.4 MCP"]
    Guard -->|"Fallback"| Flatpak["Flatpak Headless (freecadcmd)"]
    LG <--> Ckpt["SQLite Checkpointer (Strict Msgpack)"]
    Agents <--> Mem["SQLite Project Memory (Conventions, Lessons, Artifacts)"]
    Guard --> Runs["runs/<run_id>/artifacts (.FCStd, .step, .stl, .glb)"]
    Runs -->|"GET /api/artifacts/{run_id}/{file}"| UI
```

## Agents & Capabilities

- **Planner / Supervisor**: Parses prompts into structured `PartSpec`, `MeshSpec`, `SimSpec`, and `CamExportSpec` (plates, multi-hole/corner patterns, hollow pipes with cross-drilled holes) and dispatches tasks.
- **CAD Builder**: Generates and runs FreeCAD 1.1.4 `build(doc, spec)` scripts via live MCP or headless Flatpak, exporting `.FCStd`, `.step`, `.stl`, and `.glb`.
- **Mesh Prep & Simulation (HITL)**: Validates mesh watertightness, prepares CalculiX FEM decks, and pauses for human approval on fine meshes or modal/thermal solves.
- **CAM / Export**: Packages CAD exports, optional 2D SVG drawings, and GRBL G-code stubs.
- **Verifier & Repair**: Checks execution status, bounding box dimensions (prismatic & cylindrical), and artifact hashes; automatically repairs failures using full tracebacks and records lessons in SQLite memory.

## Quickstart

### 1. Start Backend (`:8000`)

**Mock mode (deterministic, offline):**
```bash
./start_backend.sh
```

**Live LLM mode (e.g., OpenAI):**
```bash
export LLM_MODE=live
export OPENAI_API_KEY="your-api-key"
export OPENAI_MODEL="gpt-4o-mini"   # optional
./start_backend.sh
```
*(Variables can also be placed in a local `.env` file in the repo root; `.env` is loaded automatically on startup without overriding exported shell variables.)*

Verify backend, FreeCAD MCP, and LLM configuration:
```bash
curl http://127.0.0.1:8000/api/health
```

### 2. Start Frontend (`:5173`)

```bash
./start_frontend.sh
```
Open **`http://localhost:5173`**. Vite proxies `/api/*` to `http://127.0.0.1:8000`.

## API Endpoints

| Endpoint | Description |
| --- | --- |
| `GET /api/health` | Status of FastAPI, FreeCAD MCP (`mcp_reachable`, `freecad_version`), and LLM config (`llm_mode`, `llm_provider`, `llm_model`, `live_llm_configured`, `fallback_reason`). |
| `POST /api/runs/stream` | Execute a prompt and stream SSE events (`node_start`, `node_end`, `plan_updated`, `artifact_created`, `verification_result`, `llm_warning`, `approval_required`, `run_completed`). |
| `POST /api/runs` | Run a prompt synchronously and return the thread state snapshot. |
| `GET /api/threads/{thread_id}` | Retrieve persisted LangGraph state for a thread. |
| `POST /api/threads/{thread_id}/approve` | Resume an interrupted HITL simulation thread (`{"approved": true, "note": "..."}`). |
| `GET /api/artifacts/{run_id}/{filename}` | Safely serve exported artifacts (`.FCStd`, `.step`, `.stl`, `.glb`, etc.). |
| `GET / PUT /api/memory/conventions` | Read or update project-wide CAD conventions (units, tolerances, defaults). |
| `GET /api/memory/lessons` | Search recorded failure lessons from past repair cycles. |

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `LLM_MODE` | `mock` | `mock` for deterministic offline runs/CI; `live` to call a configured LLM provider. |
| `LLM_PROVIDER` | *(auto)* | Optional override (`openai`, `gemini`, `anthropic`, `ollama`) when multiple keys exist. |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | *(unset)* / `gpt-4o-mini` | OpenAI credentials and model for `LLM_MODE=live`. |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | *(unset)* / `gemini-2.5-flash` | Google Gemini credentials and model for `LLM_MODE=live`. |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | *(unset)* / `claude-3-5-sonnet-latest` | Anthropic credentials and model for `LLM_MODE=live`. |
| `OLLAMA_BASE_URL` / `OLLAMA_MODEL` | *(unset)* / `qwen2.5-coder:7b` | Local Ollama endpoint and model for `LLM_MODE=live`. |
| `FREECAD_MCP_HOST` / `FREECAD_MCP_PORT` | `127.0.0.1` / `9875` | Live FreeCAD MCP XML-RPC server address. |
| `FREECAD_MCP_TIMEOUT_S` | `60` | Per-job execution timeout in seconds. |
| `FREECAD_FLATPAK_APP_ID` | `org.freecad.FreeCAD` | Flatpak app ID used for headless `freecadcmd` fallback. |
| `LANGGRAPH_STRICT_MSGPACK` | `true` | Enforces strict msgpack schema allowlisting on SQLite checkpoints. |

## Safety, Diagnostics & Guardrails

- **AST Security & FreeCAD Static Guard** (`backend/mcp_bridge/executor.py`, `backend/graph/llm.py`): Blocks forbidden imports (`subprocess`, `socket`, `ctypes`, etc.), destructive calls (`shutil.rmtree`, `os.system`, `eval`/`exec`), and common FreeCAD pitfalls (uppercase `Base.Vector.X/.Y/.Z`, read-only `.BoundBox` writes, self-imposed `BoundBox` guards).
- **No Silent LLM Fallbacks**: Every run records `live_llm_used`, `llm_provider`, `llm_model`, and `fallback_reason` in `manifest.json`, thread state, structured logs (`llm_fallback=True`), `VerificationReport.warnings`, and `llm_warning` SSE events.
- **Artifact Path Guard** (`backend/api/main.py`): Enforces safe IDs, extension allowlists, and `Path.is_relative_to()` to block path traversal.
- **Strict Msgpack Checkpointing** (`backend/memory/checkpointer.py`): Allowlists all Pydantic schemas so `LANGGRAPH_STRICT_MSGPACK=true` runs with zero warnings.

## Testing

```bash
LLM_MODE=mock LANGGRAPH_STRICT_MSGPACK=true PYTHONPATH=. \
  /home/momo/Desktop/simo_S76_25/projects_25/venv_ai/bin/pytest tests/ -v
```

Frontend typecheck:
```bash
cd frontend && npx tsc --noEmit
```

## Troubleshooting

- **Live mode falling back to deterministic script**: Check `GET /api/health` (`live_llm_configured` and `fallback_reason`) and the `llm_warning` SSE event or `runs/<run_id>/manifest.json` (`fallback_reason`). Restart the backend after editing code or environment variables.
- **FreeCAD MCP unreachable on `:9875`**: Confirm FreeCAD 1.1.4 and its MCP server are running; otherwise the executor automatically falls back to `flatpak run --command=freecadcmd org.freecad.FreeCAD`.
- **Flatpak `/tmp` isolation**: Keep `RUNS_ROOT` inside the host home directory (default `runs/`) rather than `/tmp` so Flatpak workers can read scripts and write exported files.
>>>>>>> c819779 (Update freecad_agents from local workspace)
