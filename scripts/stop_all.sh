#!/usr/bin/env bash
set -euo pipefail

# 1. Stop SilenceCut uvicorn server listening on port 8420
PIDS="$(lsof -tiTCP:8420 -sTCP:LISTEN 2>/dev/null || true)"
if [[ -n "$PIDS" ]]; then
  echo "$PIDS" | xargs kill 2>/dev/null || true
  for _ in {1..15}; do
    if ! lsof -tiTCP:8420 -sTCP:LISTEN >/dev/null 2>&1; then
      break
    fi
    sleep 0.2
  done
  REMAINING="$(lsof -tiTCP:8420 -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -n "$REMAINING" ]]; then
    echo "$REMAINING" | xargs kill -9 2>/dev/null || true
  fi
fi

# 2. Close SilenceCut tab(s) in Google Chrome if Chrome is running
if pgrep -x "Google Chrome" >/dev/null 2>&1; then
  osascript <<'EOF' >/dev/null 2>&1 || true
tell application "Google Chrome"
  repeat with w in windows
    try
      close (every tab of w whose URL starts with "http://127.0.0.1:8420")
    end try
  end repeat
end tell
EOF
fi

# 3. Quit DaVinci Resolve if running (prompts to save unsaved project)
if pgrep -x "Resolve" >/dev/null 2>&1 || pgrep -f "DaVinci Resolve.app" >/dev/null 2>&1; then
  osascript -e 'tell application "DaVinci Resolve" to quit' >/dev/null 2>&1 || true
fi

osascript -e 'display notification "Background server, Chrome tab, and DaVinci Resolve stopped." with title "SilenceCut"' >/dev/null 2>&1 || true
