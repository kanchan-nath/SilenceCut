#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OFX_BUILD_DIR="$ROOT_DIR/resolve/ofx/SilenceCutBridge/build"
SCRIPT_SRC="$ROOT_DIR/resolve/scripts/SilenceCut.lua"
RESOLVE_UTILITY_DIR="$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility"

if [[ ! -d "$OFX_BUILD_DIR/SilenceCutBridge.ofx.bundle" ]]; then
  echo "Building SilenceCutBridge.ofx.bundle..."
  make -C "$ROOT_DIR/resolve/ofx/SilenceCutBridge"
fi

mkdir -p "$RESOLVE_UTILITY_DIR"
cp "$SCRIPT_SRC" "$RESOLVE_UTILITY_DIR/SilenceCut.lua"
echo "Installed $RESOLVE_UTILITY_DIR/SilenceCut.lua"

# Remove legacy Phase 0 smoke script if present so Workspace -> Scripts stays clean
if [[ -f "$RESOLVE_UTILITY_DIR/00_lua_check.lua" ]]; then
  echo "Note: legacy smoke script still at $RESOLVE_UTILITY_DIR/00_lua_check.lua"
fi

# Combine system OFX plugins with SilenceCut's local build (zero sudo required)
export OFX_PLUGIN_PATH="/Library/OFX/Plugins:$OFX_BUILD_DIR"
launchctl setenv OFX_PLUGIN_PATH "$OFX_PLUGIN_PATH" >/dev/null 2>&1 || true

echo "Launching DaVinci Resolve with OFX_PLUGIN_PATH=$OFX_PLUGIN_PATH"
open -a "DaVinci Resolve" --env "OFX_PLUGIN_PATH=$OFX_PLUGIN_PATH"
