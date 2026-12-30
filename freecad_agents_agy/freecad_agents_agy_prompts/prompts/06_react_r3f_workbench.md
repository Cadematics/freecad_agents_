# Prompt 06 — React + TypeScript + R3F Workbench UI

Inside `/home/momo/Desktop/simo_S76_25/projects_25/portfolio_projects/freecad_agents_agy/frontend`:

## Goal
Build a clean, dark-themed engineering workbench in **React + TypeScript + Vite + Tailwind + Three.js / React Three Fiber (`@react-three/fiber`, `@react-three/drei`)** that drives the FastAPI backend.

## Core UI Panels
1. **Top Bar**:
   - App title (`FreeCAD Agent Workbench`), live status badges for **Backend API** and **FreeCAD MCP :9875**, active `thread_id` selector / "New Thread" button.
2. **Left Panel — Prompt & Agent Plan**:
   - Prompt composer (text area + Run button + `prefer_mcp` toggle).
   - Live streaming **Task Plan Timeline** showing each `TaskItem` (`planner`, `cad_builder`, `mesh_prep`, `simulation`, `cam_export`, `verifier`, `repair`) with status indicators (`pending`, `running`, `done`, `failed`).
   - **Approval Banner** when `approval_required` is triggered (Approve / Reject buttons calling `/api/threads/{thread_id}/approve`).
3. **Center Panel — Interactive 3D Viewport (R3F)**:
   - Loads exported `model.stl` (via `STLLoader` from `three/examples/jsm/loaders/STLLoader.js`) or `.glb` directly from `/api/artifacts/{run_id}/{filename}`.
   - OrbitControls, grid floor, XYZ gizmo/axes helper, lighting, wireframe toggle, and bounding-box dimension readout overlay.
4. **Right Panel — Inspector Tabs**:
   - **Artifacts**: Download links for `.FCStd`, `.step`, `.stl`, `.glb`, drawings, etc. + SHA-256 preview.
   - **Spec & Verification**: Active `PartSpec` JSON, `VerificationReport` pass/fail checks, bounding box `[X, Y, Z]`, and `retry_count`.
   - **Memory**: Editable conventions table + recent failure lessons list.
   - **Logs**: Live SSE event stream & `stderr` log viewer.

Create a typed API client in `frontend/src/api.ts` and configure Vite proxy `/api -> http://127.0.0.1:8000` in `vite.config.ts`.
