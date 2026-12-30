#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/frontend"

if [[ ! -d "node_modules" ]]; then
  echo "[start_frontend] Installing frontend dependencies..."
  npm install
fi

echo "[start_frontend] Starting Vite React + R3F Workbench at http://localhost:5173"
exec npm run dev
