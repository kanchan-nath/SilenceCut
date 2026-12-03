#!/usr/bin/env bash
set -euo pipefail

# SilenceCut Per-User Installer for macOS Apple Silicon (Zero sudo, Zero .dmg)
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
OFX_DIR="$ROOT_DIR/resolve/ofx/SilenceCutBridge"
OGRAF_SRC="$ROOT_DIR/resolve/ograf/SilenceCutPopUp"
LUA_SRC="$ROOT_DIR/resolve/scripts/SilenceCut.lua"

RESOLVE_UTILITY_DIR="$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility"
RESOLVE_OGRAF_DIR="$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Templates/Edit/Titles/OGraf"

echo "=== SilenceCut Installer (macOS Apple Silicon) ==="
echo "Repo: $ROOT_DIR"

# 1. Verify system tools
for cmd in ffmpeg node npm; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: '$cmd' is required. Install via Homebrew first." >&2
    exit 1
  fi
done

# 2. Setup Python venv + install backend + optional mlx-whisper ASR
if [[ ! -d "$BACKEND_DIR/.venv" ]]; then
  echo "[1/5] Creating Python virtual environment in backend/.venv..."
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 "$BACKEND_DIR/.venv"
  else
    python3 -m venv "$BACKEND_DIR/.venv"
  fi
else
  echo "[1/5] Reusing existing backend/.venv"
fi

echo "[2/5] Installing Python backend & Apple Silicon mlx-whisper dependencies..."
if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$BACKEND_DIR/.venv/bin/python" -e "$BACKEND_DIR[asr,dev]"
else
  "$BACKEND_DIR/.venv/bin/pip" install --upgrade pip
  "$BACKEND_DIR/.venv/bin/pip" install -e "$BACKEND_DIR[asr,dev]"
fi

# 3. Build C++ OpenFX HTTP bridge
echo "[3/5] Building SilenceCutBridge.ofx.bundle..."
make -C "$OFX_DIR"

# 4. Build Vite + TypeScript + Tailwind SPA
echo "[4/5] Building SilenceCut local web UI (frontend/dist)..."
(cd "$FRONTEND_DIR" && npm install && npm run build)

# 5. Install Resolve Utility Lua bridge + OGraf Pop-Up Captions template (per-user, no sudo)
echo "[5/5] Installing Resolve Lua bridge and OGraf Pop-Up Captions template..."
mkdir -p "$RESOLVE_UTILITY_DIR" "$RESOLVE_OGRAF_DIR"
cp "$LUA_SRC" "$RESOLVE_UTILITY_DIR/SilenceCut.lua"
rm -rf "$RESOLVE_OGRAF_DIR/SilenceCutPopUp"
cp -R "$OGRAF_SRC" "$RESOLVE_OGRAF_DIR/SilenceCutPopUp"

chmod +x "$ROOT_DIR/scripts/install.sh" "$ROOT_DIR/scripts/launch_resolve_with_silencecut.sh" "$ROOT_DIR/scripts/SilenceCut.command"

echo ""
echo "SilenceCut installed cleanly!"
echo "  1. Start engine + UI:  ./scripts/SilenceCut.command"
echo "  2. Launch Resolve:     ./scripts/launch_resolve_with_silencecut.sh"
echo "  3. Inside Resolve:     Workspace -> Scripts -> SilenceCut"
echo "  4. Open UI:            http://127.0.0.1:8420"
