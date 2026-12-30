# Prompt 07 — End-to-End Integration, Launch Scripts & Hardening

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

## Goal
Polish the entire system into a one-command runnable engineering tool with reliable scripts, documentation, and security/reliability guardrails.

## Requirements
1. Create `start_backend.sh` and `start_frontend.sh` (executable via `chmod +x`).
   - `start_backend.sh` activates `/home/momo/Desktop/simo_S76_25/projects_25/venv_ai/bin/activate`, sets `LANGGRAPH_STRICT_MSGPACK=true`, checks port `9875`, and launches `uvicorn backend.api.main:app --host 127.0.0.1 --port 8000 --reload`.
   - `start_frontend.sh` starts `npm run dev` in `frontend/`.
2. Add a safe execution checklist / basic AST validation guard in `backend/mcp_bridge/executor.py` (warning/blocking destructive OS calls like `shutil.rmtree('/')` or `subprocess` inside LLM-generated FreeCAD scripts).
3. Write a concise, accurate root `README.md` covering:
   - Architecture diagram (Mermaid) showing React -> FastAPI/SSE -> LangGraph 7-Agent Supervisor -> MCP :9875 / Flatpak Headless Fallback -> SQLite Memory & Checkpointer.
   - Quickstart commands.
   - Environment variables (`LLM_MODE`, `FREECAD_MCP_PORT`, API keys).
   - Troubleshooting FreeCAD MCP port `9875` and Flatpak sandbox paths.
