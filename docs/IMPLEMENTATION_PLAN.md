# SilenceCut — Detailed Implementation Plan & Contracts

This document specifies the exact folder layout, API/IPC contracts, and milestone acceptance criteria so any engineer can implement SilenceCut cleanly phase by phase.

---

## 1. Planned Repository Layout

```
SilenceCut/
├── README.md
├── HANDOFF.md
├── docs/
│   ├── ARCHITECTURE.md
│   ├── IMPLEMENTATION_PLAN.md
│   └── RESOLVE_FINDINGS.md          # Created during Phase 0 smoke tests
├── backend/
│   ├── pyproject.toml               # FastAPI, uvicorn, torch/onnxruntime, silero-vad, mlx-whisper, psutil, pytest
│   ├── app/
│   │   ├── main.py                  # FastAPI server + static UI mount + lifespan cleanup
│   │   ├── config.py                # Paths, memory caps, temp dir TTL, Resolve paths
│   │   ├── models/
│   │   │   └── schemas.py           # Pydantic v2 contracts (SilenceParams, CaptionStyle, BridgeCommand)
│   │   ├── core/
│   │   │   ├── ffmpeg_io.py         # Audio extraction & waveform peak generation
│   │   │   ├── silence.py           # Hybrid Silero VAD + RMS dBFS + hysteresis + frame mapper
│   │   │   ├── transcribe.py        # mlx-whisper runner + strict Metal/RAM unload
│   │   │   └── chunker.py           # Word-to-pop-up cue grouping & relative ms mapping
│   │   ├── bridge/
│   │   │   ├── manager.py           # Thread-safe command queue + futures for Resolve internal bridge
│   │   │   └── routes.py            # /bridge/register, /bridge/next-command, /bridge/result
│   │   └── api/
│   │       └── routes.py            # /api/health, /api/timeline, /api/silence/*, /api/captions/*
│   └── tests/
│       ├── test_silence_dsp.py      # Synthetic WAV + hysteresis + frame mapping tests
│       ├── test_chunker.py          # Word grouping + punctuation + gap break tests
│       └── test_bridge_queue.py     # Command queue timeout & error handling tests
├── resolve/
│   ├── scripts/
│   │   └── SilenceCut.py            # Installed to Fusion/Scripts/Utility/SilenceCut.py
│   └── ograf/
│       └── SilenceCutPopUp/
│           ├── manifest.ograf.json  # OGraf v1 manifest (supportsNonRealTime: true)
│           └── SilenceCutPopUp.js   # Deterministic goToTime() Web Component
├── frontend/                        # Clean lightweight SPA (Vanilla TS/Vite or served static HTML+JS)
│   ├── index.html
│   └── ...
├── tests/
│   └── resolve_smoke/               # Phase 0 manual verification scripts for Resolve Free 21.2
│       ├── 01_bridge_ping.py
│       ├── 02_append_subclips.py
│       └── 03_ograf_insert_test.py
└── scripts/
    └── install.sh                   # Per-user installer (no .dmg, no sudo)
```

---

## 2. Core Data & API Contracts

### 2.1 Silence Detection Request (`POST /api/silence/analyze`)
```json
{
  "source_mode": "resolve_timeline",
  "file_path": null,
  "params": {
    "noise_floor_db": -36.0,
    "auto_noise_floor": false,
    "vad_threshold": 0.45,
    "min_silence_ms": 300,
    "min_speech_ms": 180,
    "margin_before_ms": 100,
    "margin_after_ms": 150,
    "crossfade_frames": 0
  }
}
```

### 2.2 Silence Analysis Response
```json
{
  "job_id": "job_20261203_001",
  "duration_sec": 184.5,
  "fps": 30.0,
  "kept_segments": [
    {
      "index": 0,
      "start_sec": 0.42,
      "end_sec": 4.85,
      "start_frame": 12,
      "end_frame": 146
    }
  ],
  "removed_silence_sec": 42.1,
  "waveform_peaks": [0.02, 0.81, 0.14]
}
```

### 2.3 Apply Cut & Stack (`POST /api/silence/apply`)
Sends a `create_cut_timeline` command to Resolve Bridge:
```json
{
  "new_timeline_name": "MyVideo_SilenceCut",
  "items": [
    {
      "media_pool_item_id": "mpi_uuid_or_name",
      "file_path": "/path/to/video.mp4",
      "start_frame": 12,
      "end_frame": 146
    }
  ],
  "crossfade_frames": 0
}
```

### 2.4 OGraf `captionPayload` Schema (Stored Inside Each `V2` Title Clip)
```json
{
  "words": [
    { "text": "Build", "startMs": 0, "endMs": 280 },
    { "text": "this", "startMs": 280, "endMs": 510 },
    { "text": "faster", "startMs": 510, "endMs": 940 }
  ],
  "style": {
    "preset": "hormozi_pop",
    "uppercase": true,
    "popScale": 1.12,
    "popDurationMs": 90
  }
}
```
*Note:* Colors (`baseColor`, `highlightColor`, `strokeColor`, `boxColor`), `fontSize`, and `yPercent` are declared as native OGraf schema properties so users can also tweak them live inside Resolve's Inspector!

---

## 3. Milestone Execution Plan & Acceptance Gates

### Phase 0: Resolve `21.2.0` Free Smoke Tests (Mandatory First Step)
- **Tasks:**
  1. Write 3 tiny smoke scripts in `tests/resolve_smoke/`:
     - `01_bridge_ping.py`: Verify Resolve `21.2` Free `Workspace → Scripts → Utility` executes Python `3.14` (`resolve`, `fusion`, `urllib.request`) and stays responsive via background thread/timer.
     - `02_append_subclips.py`: Verify `mediaPool.CreateEmptyTimeline` + `mediaPool.AppendToTimeline` cuts linked video+audio accurately (`startFrame`/`endFrame` zero-based vs clip timecode offset).
     - `03_ograf_insert_test.py`: Validate a minimal OGraf template with `lint-ograf.py`, insert via `InsertTitleIntoTimeline` or `AppendToTimeline`, and verify how script updates its `captionPayload` input (or test `.fcpxml` fallback).
  2. Document exact verified behaviors in `docs/RESOLVE_FINDINGS.md`.
- **Gate:** User confirms Resolve Free executed all 3 checks cleanly.

### Phase 1: Backend DSP Engine + Resolve Cut & Stack
- **Tasks:**
  1. Initialize `backend/` (`pyproject.toml`, `pytest`).
  2. Implement `ffmpeg_io.py` (16 kHz mono WAV extraction + downsampled waveform peak array for UI).
  3. Implement `silence.py` (`silero-vad` + RMS dBFS + hysteresis + frame mapper).
  4. Write comprehensive unit tests (`test_silence_dsp.py`) covering clipped consonant prevention, short click rejection, and `23.976` / `29.97` / `30` / `60` fps frame alignment.
  5. Implement FastAPI `/bridge/*` + `SilenceCut.py` internal bridge and verify end-to-end cut & stack on a real test video in Resolve Free.
- **Gate:** `pytest` passes 100%; test video creates `<Name>_SilenceCut` in Resolve Free with linked V+A synced and zero gaps.

### Phase 2: Local `mlx-whisper` + `SilenceCutPopUp` OGraf Captions
- **Tasks:**
  1. Implement `transcribe.py` with `mlx-whisper` (`small` default, `large-v3-turbo-q4` option), RAM guard (`psutil`), and explicit `gc.collect()` + `mx.metal.clear_cache()`.
  2. Implement `chunker.py` (`test_chunker.py` unit tests).
  3. Implement `resolve/ograf/SilenceCutPopUp/` (`manifest.ograf.json` + deterministic `SilenceCutPopUp.js`).
  4. Validate OGraf bundle with Resolve's `lint-ograf.py` (0 errors).
  5. Wire `/api/captions/transcribe` + `/api/captions/apply` to place animated `V2` captions in Resolve Free.
- **Gate:** Captions scrub forward/backward deterministically in Resolve Edit page and export cleanly via Deliver page.

### Phase 3: Local Web UI & Interactive Workflow
- **Tasks:**
  1. Build clean local web UI (`frontend/`) served by FastAPI on `http://127.0.0.1:8420`:
     - Resolve connection badge (Connected / Waiting for Resolve Script).
     - Direct file upload OR active Resolve timeline selector.
     - Interactive waveform with green/red cut overlay + audio playback preview.
     - Transcript word editor + live HTML pop-up caption preview canvas.
     - Memory/disk health indicator in footer.
- **Gate:** Full 1-click Silence Removal + Pop-Up Caption workflow runs smoothly under `< 2.5 GB` peak SilenceCut RAM.

### Phase 4: Per-User Installer (`scripts/install.sh`)
- **Tasks:**
  1. Create `scripts/install.sh` to create `backend/.venv`, install dependencies, link/copy `SilenceCut.py` to `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/`, and link `SilenceCutPopUp` to `.../Fusion/Templates/Edit/Titles/OGraf/`.
  2. Document launch & uninstall steps in `README.md`.
- **Gate:** Fresh install completes cleanly with zero `sudo` and zero `.dmg`.
