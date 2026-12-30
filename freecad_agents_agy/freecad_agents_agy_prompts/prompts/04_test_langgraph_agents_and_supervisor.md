# Test Prompt 04 — Verify Full Multi-Agent LangGraph Flow

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

1. Write `tests/test_graph_workflow.py` using `LLM_MODE=mock` and `LANGGRAPH_STRICT_MSGPACK=true`:
   - **Test 1 (Happy path)**: Prompt `"Create an 80x40x6mm bracket with a 5mm hole and export STEP and STL"` -> executes `planner -> cad_builder -> verifier -> cam_export -> verifier -> END`, produces all artifacts, `retry_count == 0`.
   - **Test 2 (Repair loop)**: Inject a deliberate failure on attempt 1 -> confirm `verifier` routes to `repair`, `ProjectMemoryStore` records a failure lesson, and attempt 2 succeeds within `max_retries`.
   - **Test 3 (Thread resume)**: Invoke with `thread_id="test-thread-04"`, reload `app.get_state(config)` from SQLite, verify `plan`, `latest_manifest`, and `artifacts` survive reload with zero warnings.
2. Run `LLM_MODE=mock LANGGRAPH_STRICT_MSGPACK=true PYTHONPATH=. pytest tests/test_graph_workflow.py -v -s`.
3. Report the node transition trace, final `plan` statuses, and artifact list.
