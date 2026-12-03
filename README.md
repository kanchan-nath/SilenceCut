# SilenceCut

Local-first, Apple Silicon-optimized **AutoCut alternative** for **DaVinci Resolve Free Edition (21.2+)** on macOS.

**Current Status:** Phases 0–4 Implemented (Silence DSP Engine + OFX/Lua Resolve Free Bridge + Local `mlx-whisper` & `SilenceCutPopUp` OGraf Captions + Vite/TypeScript/Tailwind Web UI + Per-User Installer).

---

## Core Features

1. **Silence Removal (Cut & Stack on New Timeline):**
   - Inspects active Resolve timeline (`V1`) or a standalone local media file.
   - Hybrid **Silero Neural VAD + RMS dBFS noise gate + hysteresis padding** (`backend/app/core/silence.py`).
   - Cuts linked video + audio at exact native clip frame boundaries and ripple-stacks kept segments onto a new non-destructive timeline (`<Timeline>_SilenceCut`).
2. **Pop-Up Captions (Native Editable Resolve OGraf Titles):**
   - Local Apple Silicon Metal transcription via **`mlx-whisper`** (`mlx-community/whisper-small-mlx` default ~500 MB RAM, `large-v3-turbo-q4` selectable) with automatic RAM swap guard and immediate `gc.collect()` + `mx.metal.clear_cache()` cleanup.
   - Smart word-to-cue chunker (`backend/app/core/chunker.py`) + inline editable cues + live pop-up preview.
   - Places deterministic, scrub-safe **OGraf** HTML title clips (`resolve/ograf/SilenceCutPopUp/`) onto Track `V2` — zero cloud cost, zero baked overlays.
3. **Local Studio Web UI (`http://127.0.0.1:8420`):**
   - Vite + React + TypeScript + Tailwind v4 SPA served directly by FastAPI from `frontend/dist/`.
   - Live Resolve Bridge status, Canvas waveform cut map, DSP sliders, live OGraf caption previewer, and MacBook M2 RAM/`/tmp` health bar.

---

## Quick Start (Zero `sudo`, Zero `.dmg`)

### 1. Install (One-Time)
```bash
./scripts/install.sh
```
This sets up `backend/.venv` (with `mlx-whisper` & `pytest`), builds `SilenceCutBridge.ofx.bundle`, builds `frontend/dist/`, and installs `SilenceCut.lua` + `SilenceCutPopUp` into your per-user DaVinci Resolve Fusion folders.

### 2. Run
1. Start the local engine & open the web UI:
   ```bash
   ./scripts/SilenceCut.command
   ```
2. Launch DaVinci Resolve Free with the local OFX bridge path:
   ```bash
   ./scripts/launch_resolve_with_silencecut.sh
   ```
3. Inside DaVinci Resolve, click **`Workspace → Scripts → SilenceCut`** once per session.
4. Use the UI at **`http://127.0.0.1:8420`**.

### 3. Run Backend Tests
```bash
cd backend && .venv/bin/pytest -v
```

### 4. Uninstall
```bash
rm -f "$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/SilenceCut.lua"
rm -rf "$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Templates/Edit/Titles/OGraf/SilenceCutPopUp"
```

---

## Documentation

- **[`docs/RESOLVE_FINDINGS.md`](./docs/RESOLVE_FINDINGS.md)** — Verified Resolve `21.2.0` Free Edition sandbox, FPS, `AppendToTimeline`, and OGraf findings.
- **[`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md)** — System topology, DSP & OGraf formulas, and MacBook M2 health guardrails.
- **[`docs/IMPLEMENTATION_PLAN.md`](./docs/IMPLEMENTATION_PLAN.md)** — API/IPC contracts and phase acceptance criteria.
