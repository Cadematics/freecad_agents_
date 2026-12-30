# Prompt 03 — Project Memory & Strict Msgpack Checkpointing

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

## Goal
Implement both **short-term thread checkpointing** (LangGraph `SqliteSaver` with strict msgpack allowlisting) and **long-term project memory** (SQLite conventions + failure lessons + artifact registry) outside `AgentState` so state stays small and resumable.

## Requirements
1. Create `backend/memory/store.py` (`ProjectMemoryStore`):
   - SQLite tables:
     - `conventions(key PRIMARY KEY, value_json, updated_at)` — default units, tolerances, preferred materials, default exports.
     - `failure_lessons(id, job_id, agent, error_signature, fix_note, created_at)` — searchable past CAD/FEM/MCP failures so Repair and Planner learn across runs.
     - `artifacts(id, thread_id, run_id, kind, path, sha256, size_bytes, created_at)` — persistent registry of generated files.
   - Clean CRUD methods: `set_convention`, `get_conventions`, `record_failure_lesson`, `search_lessons`, `register_artifacts`, `list_thread_artifacts`.
2. Create `backend/memory/checkpointer.py`:
   - `build_sqlite_checkpointer(db_path: Path) -> SqliteSaver`
   - Configures `JsonPlusSerializer(allowed_msgpack_modules=[...])` explicitly listing every Pydantic model in `backend.core.schemas` and `backend.graph.state` so `LANGGRAPH_STRICT_MSGPACK=true` works with **zero warnings or errors**.
3. Keep database connections thread-safe (`check_same_thread=False`).
