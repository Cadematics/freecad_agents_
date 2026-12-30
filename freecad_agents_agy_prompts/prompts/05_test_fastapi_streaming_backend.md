# Test Prompt 05 — Verify FastAPI Endpoints & SSE Stream

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

1. Write `tests/test_api.py` using FastAPI `TestClient` / `httpx`:
   - `GET /api/health` returns `200` and reports MCP status.
   - `PUT /api/memory/conventions` + `GET /api/memory/conventions` round-trip properly.
   - `POST /api/runs/stream` emits valid SSE events (`node_start`, `plan_updated`, `verification_result`, `run_completed`).
   - `GET /api/threads/{thread_id}` returns the persisted `plan` and `artifacts`.
   - `GET /api/artifacts/{run_id}/model.stl` returns `200` with non-zero content, and path-traversal attempts like `../../etc/passwd` return `400`/`404`.
2. Run `LLM_MODE=mock LANGGRAPH_STRICT_MSGPACK=true PYTHONPATH=. pytest tests/test_api.py -v -s`.
3. Confirm all API tests pass.
