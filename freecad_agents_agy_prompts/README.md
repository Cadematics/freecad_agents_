# FreeCAD Agentic Orchestration — Antigravity Prompt Pack

Working folder on your Linux machine:
`/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`

Preconditions (already verified):
- FreeCAD 1.1.4 (Flatpak `org.freecad.FreeCAD`) is **open** on your workstation.
- FreeCAD MCP server is running on **`localhost:9875`** (JSON-RPC / socket bridge).
- Backend stack: **Python 3.12 (`venv_ai`), FastAPI, LangGraph (`StateGraph` + `SqliteSaver` with strict msgpack allowlist), Pydantic v2**.
- Frontend stack: **React + TypeScript + Vite + Three.js / React Three Fiber (R3F)**.

## Execution Order
Give these prompts to Antigravity **one phase at a time** (do not skip the test prompt after each build prompt):

| Step | Build Prompt | Test Prompt |
| :--- | :--- | :--- |
| 01 | `prompts/01_scaffold_and_schemas.md` | `prompts/01_test_scaffold_and_schemas.md` |
| 02 | `prompts/02_freecad_mcp_bridge.md` | `prompts/02_test_freecad_mcp_bridge.md` |
| 03 | `prompts/03_memory_and_checkpointing.md` | `prompts/03_test_memory_and_checkpointing.md` |
| 04 | `prompts/04_langgraph_agents_and_supervisor.md` | `prompts/04_test_langgraph_agents_and_supervisor.md` |
| 05 | `prompts/05_fastapi_streaming_backend.md` | `prompts/05_test_fastapi_streaming_backend.md` |
| 06 | `prompts/06_react_r3f_workbench.md` | `prompts/06_test_react_r3f_workbench.md` |
| 07 | `prompts/07_e2e_integration_and_hardening.md` | `prompts/07_test_e2e_integration_and_hardening.md` |

## Agent Architecture Overview
1. **Planner / Supervisor** — Parses natural-language user prompts into a typed DAG (`list[TaskItem]`), delegates to specialist nodes, enforces human-in-the-loop approval gates (`interrupt()`), and decides completion or escalation.
2. **CAD Builder Agent** — Writes parametric FreeCAD Python code (`Part`, `PartDesign`, `Sketcher`, `Draft`) and executes it via the live MCP bridge on port `9875` (with headless `freecadcmd` Flatpak fallback).
3. **Mesh & Prep Agent** — Repairs solids, validates watertightness, assigns boundary/face groups, and generates meshes via Gmsh / FreeCAD Mesh/FEM.
4. **Simulation Agent** — Sets up and runs FreeCAD FEM (CalculiX static stress, modal, heat conduction) and exports solver-ready artifacts.
5. **CAM / Drawing / Export Agent** — Handles TechDraw 2D drawings (DXF/PDF), Path/CAM toolpaths (G-code), and neutral/web exports (`.FCStd`, `.step`, `.stl`, `.glb`/`.obj`).
6. **Verifier / Critic Agent** — Deterministic geometry, unit, bounding-box, watertightness, and convergence auditor. Emits `PASS`/`FAIL` + targeted diagnostics.
7. **Repair Agent** — Consumes `validation_errors` + `stderr` + project memory lessons to patch the spec or script within `max_retries` (default `3`).
