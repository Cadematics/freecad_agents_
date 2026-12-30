# Test Prompt 03 — Verify Memory Store & Strict Msgpack

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

1. Write `tests/test_memory.py` verifying:
   - `ProjectMemoryStore` persists and updates conventions, records/retrieves failure lessons, and registers/lists artifacts using a temporary SQLite DB.
   - `build_sqlite_checkpointer()` compiles cleanly and round-trips a `CADOrchestratorState` containing `TaskItem`, `PartSpec`, `MeshSpec`, `SimSpec`, `CamExportSpec`, `RunManifest`, `ArtifactRef`, and `VerificationReport`.
2. Run the test suite with strict msgpack enabled:
   `LANGGRAPH_STRICT_MSGPACK=true PYTHONPATH=. pytest tests/test_memory.py -v`
3. Confirm **zero** unregistered-type warnings and **100%** pass rate.
