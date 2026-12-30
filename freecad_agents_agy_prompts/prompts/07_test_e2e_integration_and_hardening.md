# Test Prompt 07 — Full End-to-End System Verification

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

1. Verify `start_backend.sh` and `start_frontend.sh` exist and are executable (`ls -l *.sh`).
2. Run the entire pytest suite with strict msgpack:
   `LLM_MODE=mock LANGGRAPH_STRICT_MSGPACK=true PYTHONPATH=. pytest tests/ -v`
3. Start the backend temporarily, verify `GET http://127.0.0.1:8000/api/health` returns `200` and sees FreeCAD MCP on port `9875`.
4. Send one end-to-end bracket creation prompt through `POST /api/runs/stream`, verify `model.FCStd`, `model.step`, and `model.stl` exist on disk and are served by `/api/artifacts/{run_id}/...`.
5. Cleanly stop the temporary backend process and print a final summary table of all tests and checks.
