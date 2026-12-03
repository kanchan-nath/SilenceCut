#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SMOKE_DIR="$REPO_ROOT/tests/resolve_smoke"

RESOLVE_SCRIPTS_DIR="$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility"
RESOLVE_OGRAF_DIR="$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Templates/Edit/Titles/OGraf/SilenceCutSmokePopUp"
LINTER="/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/OGraf HTML Templates/Scripts/lint-ograf.py"

echo "1) Validating SilenceCutSmokePopUp OGraf template..."
python3 "$LINTER" "$SMOKE_DIR/SilenceCutSmokePopUp"

echo "2) Installing Phase 0 smoke scripts directly into Resolve Utility scripts dir..."
mkdir -p "$RESOLVE_SCRIPTS_DIR"
cp "$SMOKE_DIR/00_lua_check.lua" "$RESOLVE_SCRIPTS_DIR/"
cp "$SMOKE_DIR/01_bridge_ping.py" "$RESOLVE_SCRIPTS_DIR/"
cp "$SMOKE_DIR/02_append_subclips.py" "$RESOLVE_SCRIPTS_DIR/"
cp "$SMOKE_DIR/03_ograf_insert_test.py" "$RESOLVE_SCRIPTS_DIR/"

echo "3) Installing SilenceCutSmokePopUp OGraf template..."
mkdir -p "$RESOLVE_OGRAF_DIR"
cp "$SMOKE_DIR/SilenceCutSmokePopUp/SilenceCutSmokePopUp.ograf.json" "$RESOLVE_OGRAF_DIR/"
cp "$SMOKE_DIR/SilenceCutSmokePopUp/SilenceCutSmokePopUp.js" "$RESOLVE_OGRAF_DIR/"

echo "4) Creating /tmp/SilenceCutSmokePopUp.ograf archive for MediaPool import test..."
(
  cd "$SMOKE_DIR/SilenceCutSmokePopUp"
  rm -f /tmp/SilenceCutSmokePopUp.ograf
  zip -q -r /tmp/SilenceCutSmokePopUp.ograf SilenceCutSmokePopUp.ograf.json SilenceCutSmokePopUp.js
)

echo "Done!"
echo "Next: Open/Restart DaVinci Resolve, then run Workspace -> Scripts -> Utility -> SilenceCutSmoke -> 01/02/03."
