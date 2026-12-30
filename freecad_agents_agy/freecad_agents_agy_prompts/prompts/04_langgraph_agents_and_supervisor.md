# Prompt 04 — Multi-Agent LangGraph System (All 7 Agents)

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

## Goal
Build the full `StateGraph` orchestrating user text prompts through all specialist agents with bounded retries, memory integration, and human-in-the-loop approval hooks (`interrupt()`).

## Agents to Implement (`backend/graph/agents/`)
1. **`planner_supervisor.py` (Planner / Supervisor Agent)**:
   - Reads `user_prompt`, project conventions, and recent failure lessons.
   - Outputs structured `plan: list[TaskItem]` and initial `PartSpec` (plus `MeshSpec` / `SimSpec` / `CamExportSpec` when requested).
   - Routes execution sequentially/conditionally based on pending tasks in `plan`.
2. **`cad_builder.py` (CAD Builder Agent)**:
   - Generates or updates parametric FreeCAD Python script implementing `build(doc, spec)`.
   - Executes via `backend.mcp_bridge.executor.run_freecad_job()`.
   - Updates `latest_manifest` and registers artifacts in `ProjectMemoryStore`.
3. **`mesh_prep.py` (Mesh & Prep Agent)**:
   - Inspects solid validity / watertightness via MCP/FreeCAD, prepares boundary/face groups, and generates analysis meshes when `mesh_spec` is present.
4. **`simulation.py` (Simulation Agent)**:
   - Configures FreeCAD FEM analysis objects (material, constraints, loads, CalculiX solver setup) when `sim_spec` is present and logs results/warnings.
   - Marks `approval_required = True` before expensive solves if needed.
5. **`cam_export.py` (CAM / Drawing / Export Agent)**:
   - Exports requested neutral/web formats (`.FCStd`, `.step`, `.stl`, `.glb`/`.obj`), optional TechDraw 2D sheets (DXF/PDF), and Path/CAM G-code stubs when requested.
6. **`verifier.py` (Verifier / Critic Agent)**:
   - Runs deterministic checks (`backend/mcp_bridge/verifier.py`) + checks plan task outputs.
   - Produces `VerificationReport(passed, errors, warnings, checks)`.
   - On fail -> routes to `repair`; on pass -> routes to `planner` for the next pending task or `END`.
7. **`repair.py` (Repair Agent)**:
   - Records the failure signature in `ProjectMemoryStore`.
   - Applies targeted diagnostic/patch instructions to `current_script` or `active_spec`.
   - Enforces `retry_count <= max_retries`; routes back to the failed agent or stops cleanly with an explanation.

## Graph Assembly (`backend/graph/workflow.py`)
- Wire `START -> planner -> (cad_builder | mesh_prep | simulation | cam_export | END)`.
- Every specialist node routes to `verifier` after execution.
- `verifier` routes conditionally to `repair` (on failure), `planner` (on pass with remaining tasks), or `END`.
- Compile with `build_sqlite_checkpointer()` from `backend/memory/checkpointer.py`.
- Provide a clean `LLMProvider` interface in `backend/graph/llm.py` supporting:
  - Deterministic mock/rule mode (`LLM_MODE=mock`) for offline CI testing.
  - Real configurable LLM mode (`LLM_MODE=live`) using environment variables (`OPENAI_API_KEY` / `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` / Ollama base URL) so Antigravity does not hardcode secrets.
