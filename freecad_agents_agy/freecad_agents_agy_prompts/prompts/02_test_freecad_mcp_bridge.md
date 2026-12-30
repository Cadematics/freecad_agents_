# Test Prompt 02 — Verify FreeCAD MCP Bridge & Artifacts

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

1. Run a live connectivity check against `127.0.0.1:9875` using `FreeCADMCPClient.ping()` and print the FreeCAD version returned by the open instance.
2. Write `tests/test_mcp_bridge.py` covering:
   - Live MCP execution of `examples/sample_bracket.py` (producing `.FCStd`, `.step`, `.stl`, and verifying `bbox.size == [80.0, 40.0, 6.0]` within `1e-3`).
   - Deterministic `verifier.py` failing on a deliberately wrong `expected_size` or syntax-error script.
   - Headless Flatpak fallback execution when `prefer_mcp=False`, verifying `manifest.backend == "flatpak_headless"` and all artifact SHA-256 hashes are populated.
3. Run `PYTHONPATH=. pytest tests/test_mcp_bridge.py -v -s` and confirm all tests pass.
4. Print the generated `run_id`, `manifest.json`, and `ls -la` of the `artifacts/` directory.
