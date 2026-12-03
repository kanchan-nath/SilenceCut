# SilenceCut

Local-first, Apple Silicon-optimized **AutoCut alternative** for **DaVinci Resolve Free Edition (21.2+)** on macOS.

**Current Status:** Architecture & Engineering Plan Complete (v0 Planning Baseline — **no application code implemented yet**).

---

## Core Objectives (v1 → v2)

1. **Silence Removal (Cut & Stack on New Timeline):**
   - Inspect active Resolve timeline (or uploaded video + linked audio clips).
   - Detect speech vs. silence using **Hybrid Neural VAD (`silero-vad`) + RMS dBFS noise gate + hysteresis padding**.
   - Cut linked video + audio cleanly at exact timeline frame boundaries and ripple-stack kept clips onto a brand-new timeline (`<Timeline>_SilenceCut`) with zero gaps.
2. **Pop-Up Captions (Native Editable Resolve Titles):**
   - Transcribe kept speech locally using **Apple Silicon Metal-accelerated `mlx-whisper`** (zero cloud cost, offline, Indian English / Hinglish friendly).
   - Group words into punchy pop-up chunks (`1–4` words) with an editable transcript/preview UI.
   - Render smooth, deterministic **pop-up + active-word highlight** captions on Track `V2` using Resolve `21.2`'s native **OGraf HTML Templates** (`WKWebView`) — **no C++ OpenFX build and no `.dmg` installer required**.
3. **v2 Extensibility:** Clean job & controller architecture ready for future modules (Auto-Zoom, Repeat/Retake Removal, Auto-Reframe, B-Roll).

---

## Target Environment (Verified)

| Component | Verified Value |
| :--- | :--- |
| **Machine** | Apple Silicon (`arm64`), MacBook M2, 16 GB Unified RAM, 256 GB SSD (~100 GB free) |
| **OS** | macOS `27.2.1` (Build `26B131`) |
| **NLE** | DaVinci Resolve `21.2.0` **Free Edition** (`/Applications/DaVinci Resolve/DaVinci Resolve.app`) |
| **System Tools** | `ffmpeg` (`/opt/homebrew/bin/ffmpeg`), `python3` (`3.14`), `node` (`v24.12.0`) |
| **Resolve Built-in Scripting** | Resolve `21.2` embeds Python `3.14` + LuaJIT `5.1` + OGraf (`WKWebView`) |

---

## Hardware & MacBook Health Budget

Designed specifically to stay **lightweight and safe** on an **M2 / 16 GB RAM / 256 GB SSD**:

- **Silence Removal:** `< 300 MB` RAM, finishes a 10-min clip in ~2–5s. Zero GPU/thermal stress.
- **Pop-Up Captions (`mlx-whisper`):** Defaults to `small` (~500 MB RAM) or `large-v3-turbo` 4-bit (~1.0 GB RAM), **never** `large-v3` fp16 (~3–4 GB). Loads model on-demand and explicitly frees RAM/Metal cache immediately after transcription (`gc.collect()` + `mx.metal.clear_cache()`).
- **SSD Protection:** Streams `16 kHz` mono PCM WAV (`~1.9 MB/min`) to `/tmp` and deletes immediately after processing. Never duplicates source video files or renders intermediate ProRes/PNG caption overlays.
- **Sequential Guard:** Never runs Whisper inference concurrently with Resolve export/render.

---

## Repository Documents (Start Here)

- **[`HANDOFF.md`](./HANDOFF.md)** — Exact state of discovery, what is verified vs. unverified, and step-by-step execution checklist for the next engineer/agent.
- **[`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md)** — Deep technical design: Resolve Free internal Lua/Python bridge, Silence Removal DSP formula, OGraf Pop-Up Captions formula, and Memory/SSD safeguards.
- **[`docs/IMPLEMENTATION_PLAN.md`](./docs/IMPLEMENTATION_PLAN.md)** — Planned directory structure, HTTP/IPC/OGraf JSON contracts, and Phase 0–4 build milestones with acceptance tests.
