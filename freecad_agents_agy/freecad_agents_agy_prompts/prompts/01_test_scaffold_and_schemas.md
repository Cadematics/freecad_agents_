# Test Prompt 01 — Verify Scaffold & Canonical Schemas

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

1. Verify every directory and file from Prompt 01 exists using `ls` / `tree`.
2. Write `tests/test_schemas.py` with `pytest` tests verifying:
   - `PartSpec`, `MeshSpec`, `SimSpec`, `CamExportSpec`, `RunManifest`, `ArtifactRef`, `TaskItem`, `VerificationReport`, and `CADOrchestratorState` all validate and round-trip via `.model_dump_json()` / `.model_validate_json()`.
   - Invalid units or invalid `status` values raise `ValidationError`.
   - `Settings` loads default `FREECAD_MCP_PORT == 9875` and `FREECAD_MCP_HOST == "127.0.0.1"`.
3. Run `PYTHONPATH=. pytest tests/test_schemas.py -v` and confirm all tests pass.
4. Report the exact output and any issues fixed.
