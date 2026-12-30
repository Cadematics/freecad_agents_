#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_ACTIVATE="/home/momo/Desktop/simo_S76_25/projects_25/venv_ai/bin/activate"
if [[ -f "$VENV_ACTIVATE" ]]; then
  # shellcheck disable=SC1090
  source "$VENV_ACTIVATE"
else
  echo "ERROR: Python virtual environment not found at $VENV_ACTIVATE" >&2
  exit 1
fi

export LANGGRAPH_STRICT_MSGPACK=true
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"

MCP_HOST="${FREECAD_MCP_HOST:-127.0.0.1}"
MCP_PORT="${FREECAD_MCP_PORT:-9875}"

if python -c "import socket; s = socket.create_connection(('$MCP_HOST', int('$MCP_PORT')), timeout=2); s.close()" 2>/dev/null; then
  echo "[start_backend] FreeCAD MCP reachable at ${MCP_HOST}:${MCP_PORT}"
else
  echo "[start_backend] WARNING: FreeCAD MCP not reachable at ${MCP_HOST}:${MCP_PORT} — headless Flatpak fallback will be used."
fi

BACKEND_PORT="${BACKEND_PORT:-8000}"
echo "[start_backend] Starting FastAPI server at http://127.0.0.1:${BACKEND_PORT} (LANGGRAPH_STRICT_MSGPACK=$LANGGRAPH_STRICT_MSGPACK, LLM_MODE=${LLM_MODE:-mock})"
exec uvicorn backend.api.main:app --host 127.0.0.1 --port "$BACKEND_PORT" --reload
