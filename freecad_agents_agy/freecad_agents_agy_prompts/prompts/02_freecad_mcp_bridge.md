# Prompt 02 — FreeCAD MCP Bridge (Port 9875) + Headless Fallback

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy`:

## Context
- FreeCAD 1.1.4 (Flatpak `org.freecad.FreeCAD`) is **currently open**.
- The FreeCAD MCP server is running on **`127.0.0.1:9875`**.

## Goal
Build a robust, isolated execution bridge that talks to the live FreeCAD MCP server on port `9875` as primary transport, with a clean fallback to headless `flatpak run --command=freecadcmd org.freecad.FreeCAD` if MCP is unreachable.

## Requirements
1. First, probe `127.0.0.1:9875` (TCP/socket/JSON-RPC handshake) to inspect the exact protocol and available commands of the running FreeCAD MCP server before writing the client wrapper.
2. Create `backend/mcp_bridge/client.py`:
   - `FreeCADMCPClient(host="127.0.0.1", port=9875, timeout=60)`
   - Methods: `ping()`, `get_document_info()`, `execute_python(code: str)`, `create_document(name: str)`, `save_document(path: Path)`, `export_shape(object_names, format, out_path)`.
   - Graceful timeout handling, structured error returns, and connection retry with short backoff.
3. Create `backend/mcp_bridge/headless_fallback.py`:
   - Isolated per-run folder under `runs/<run_id>/work` and `runs/<run_id>/artifacts`.
   - Writes `job_config.json` and `bootstrap_worker.py` so Flatpak `freecadcmd` does not depend on `--env=` or Boost `--pass` quirks.
   - Emits a validated `RunManifest` even on crash or timeout.
4. Create `backend/mcp_bridge/executor.py`:
   - Unified `run_freecad_job(spec: PartSpec, script_code: str, prefer_mcp: bool = True) -> tuple[RunManifest, list[ArtifactRef]]`.
   - Always computes SHA-256 checksums for every exported artifact (`ArtifactRef`).
   - Always returns `bounding_box`, `exported` map, `backend` (`"mcp"` or `"flatpak_headless"`), and full `stderr`.
5. Create `backend/mcp_bridge/verifier.py`:
   - Deterministic checks: runner status `ok`, non-empty positive bounding box, expected `(length, width, thickness)` within tolerance, file existence and non-zero byte size.
6. Create `examples/sample_bracket.py` implementing `build(doc, spec)` for an `80 x 40 x 6 mm` bracket with a `5 mm` radius through-hole.

Preserve strict isolation so a bad script error never crashes the FastAPI process.
