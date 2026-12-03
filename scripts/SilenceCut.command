#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"

echo "Starting SilenceCut local engine at http://127.0.0.1:8420 ..."
(sleep 1.5 && open "http://127.0.0.1:8420") &

cd "$BACKEND_DIR"
exec "$BACKEND_DIR/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8420
