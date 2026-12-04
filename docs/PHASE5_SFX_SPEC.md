# Phase 5: Auto-SFX Engine — Technical Spec & Architecture

## Overview

Phase 5 adds a local-first, voice-aware **Auto-SFX Engine** to `SilenceCut` without disturbing Phases 0–4 or introducing heavy GPU/RAM dependencies on Apple Silicon (MacBook M2, 16 GB RAM).

All Phase 5 modules are isolated in dedicated files:
- `backend/app/models/sfx_schemas.py` — Pydantic request/response contracts
- `backend/app/core/sfx_library.py` — Local SFX ingestion, dead-air trimming, `peak_offset_ms` analysis, dialogue LUFS measurement, and voice-relative pre-leveling
- `backend/app/core/visual_cues.py` — Lightweight `ffmpeg` scene-cut detection (zero OpenCV dependency)
- `backend/app/core/sfx_planner.py` — Transcript + visual cue planner (heuristic / Gemini free API / Ollama) with editorial guardrails
- `backend/app/api/sfx_routes.py` — FastAPI `/api/sfx/*` router mounted in `backend/app/main.py`
- `sfx_library/` — User-curated royalty-free SFX folder organized by category

---

## 1. Local SFX Library & Auto-Trim Pipeline

Users drop royalty-free `.wav`/`.mp3`/`.m4a`/`.flac`/`.ogg` files into `sfx_library/<category>/`:
- `whoosh/`, `pop/`, `click/`, `riser/`, `hit/`, `ui/`, `ambient/`

On index (`POST /api/sfx/reindex`), `sfx_library.py`:
1. Decodes each raw audio file to 16 kHz mono float32 for fast envelope analysis.
2. **Strips leading & trailing dead air** below `-45 dBFS` (retaining a `10 ms` lead pad and `20 ms` tail pad to avoid hard-edge clicks).
3. Computes **`peak_offset_ms`** (the 20 ms RMS peak inside the trimmed clip):
   - **Start-aligned (`pop`, `click`, `ui`, `hit`, `ambient`):** `peak_offset_ms = 0` so the sound starts on the exact target timestamp.
   - **Peak-aligned (`whoosh`, `riser`):** `peak_offset_ms` equals the exact RMS apex offset so placement at `t - peak_offset_ms` lands the loudest sweep directly on the cut/emphasis frame.
4. Exports a clean, trimmed `48 kHz` stereo 16-bit PCM `.wav` to `sfx_library/.cache/` and records metadata + integrated LUFS in `sfx_library/.cache/sfx_index.json`.

---

## 2. Voice-Relative Loudness & Speech-Overlap Attenuation

Because DaVinci Resolve's scripting API does not expose audio clip `Volume` or track fader controls, `SilenceCut` pre-levels each job's SFX clips via `ffmpeg` into `/tmp/silencecut/<job_id>/sfx/` before Resolve import:

| Category | Sync Mode | Offset vs. Dialogue LUFS | Fade-In / Fade-Out |
| --- | --- | --- | --- |
| `click` | `start` | `-17.0 dB` | `5 ms` / `20 ms` |
| `pop` | `start` | `-16.0 dB` | `5 ms` / `20 ms` |
| `ui` | `start` | `-16.0 dB` | `5 ms` / `25 ms` |
| `whoosh` | `peak` | `-13.0 dB` | `15 ms` / `40 ms` |
| `riser` | `peak` | `-12.0 dB` | `30 ms` / `20 ms` |
| `hit` | `start` | `-11.0 dB` | `5 ms` / `50 ms` |
| `ambient` | `start` | `-22.0 dB` | `80 ms` / `120 ms` |

- **Dialogue Reference:** Measured from the job's voiceover WAV using `ffmpeg ebur128` (default fallback `-16.0 LUFS`).
- **Speech-Overlap Attenuation:** Using the Silero VAD `speech_intervals` from `silence.py`, any SFX cue overlapping active speech automatically receives an additional **`-5.0 dB`** attenuation so the voiceover stays clear and dominant.
- **Peak Safety Limiter:** Calculated gain is clamped so the rendered clip never exceeds `-1.0 dBFS` true peak.

---

## 3. Post-SilenceCut Timeline Sync & Track Alternation

SFX timestamps are always anchored to the **post-SilenceCut** timeline clock:

```text
recordFrame = max(
    timeline_start_frame,
    timeline_start_frame + round((timestamp_sec - peak_offset_ms / 1000.0) * timeline_fps)
)
```

- **Track Alternation (`A2` / `A3`):** The planner tracks `track_busy_until_frame` for audio tracks `2` and `3`. If `A2` is still playing a previous SFX tail at `recordFrame`, the new cue automatically spills to `A3` (and vice versa).
- **Cooldown Guardrails:**
  - `subtle`: minimum `8.0 s` between cues
  - `balanced`: minimum `5.0 s` between cues
  - `energetic`: minimum `2.5 s` between cues

---

## 4. Resolve Bridge Contract (`apply_sfx`)

When `resolve/scripts/SilenceCut.lua` is ready to add the `apply_sfx` handler (deferred while another agent edits `SilenceCut.lua`), the backend emits:

```json
{
  "command": "apply_sfx",
  "payload": {
    "binName": "SilenceCut_SFX",
    "clips": [
      {
        "filePath": "/tmp/silencecut/<job_id>/sfx/cue_001_whoosh.wav",
        "trackIndex": 2,
        "recordFrame": 86512,
        "durationFrames": 18,
        "category": "whoosh",
        "label": "whoosh_fast_01"
      }
    ]
  }
}
```

In Lua, `apply_sfx` imports all unique `filePath` values into `SilenceCut_SFX` via `MediaPool.ImportMedia` and places them via `MediaPool.AppendToTimeline` with `mediaType = 2` (audio only), `trackIndex = clip.trackIndex`, and `recordFrame = clip.recordFrame`.
