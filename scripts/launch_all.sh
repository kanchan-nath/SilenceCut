#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
LOG_FILE="/tmp/silencecut-server.log"

# 1. Start SilenceCut backend if port 8420 is not already listening
if ! nc -z 127.0.0.1 8420 >/dev/null 2>&1; then
  cd "$BACKEND_DIR"
  nohup "$BACKEND_DIR/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8420 >"$LOG_FILE" 2>&1 </dev/null &
  for _ in {1..30}; do
    if nc -z 127.0.0.1 8420 >/dev/null 2>&1; then
      break
    fi
    sleep 0.2
  done
fi

# 2. Open SilenceCut frontend in Chrome (fallback to default browser)
open -a "Google Chrome" "http://127.0.0.1:8420" >/dev/null 2>&1 || open "http://127.0.0.1:8420"

# 3. Launch DaVinci Resolve with SilenceCut OFX & Lua bridge
"$ROOT_DIR/scripts/launch_resolve_with_silencecut.sh"
