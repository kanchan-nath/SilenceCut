# SilenceCut — System Architecture

## 1. High-Level Design Principles

1. **Resolve Free Compatibility First:** Never depend on DaVinci Resolve Studio's external scripting IPC (`fusionscript` port `1144` / external `scriptapp("Resolve")`). All Resolve mutations execute **inside** Resolve's own script host via an internal Bridge Script placed in `Fusion/Scripts/Utility/`, talking to SilenceCut's local HTTP/WebSocket daemon on `127.0.0.1:8420`.
2. **Non-Destructive Timeline Workflow:** Silence removal always creates a **new timeline** (`<Name>_SilenceCut`) rather than destructively mutating the user's original edit.
3. **Native Graphics Over Baked Video:** Pop-up captions render natively inside Resolve `21.2` via **OGraf HTML Templates** (`WKWebView`), keeping every caption clip trimmable, re-styleable in the Inspector, and zero-cost on SSD storage.
4. **MacBook M2 (16 GB RAM / 256 GB SSD) Resource Discipline:**
   - Never run Whisper and Resolve rendering concurrently (global job mutex).
   - Never keep Whisper weights resident in RAM when idle.
   - Never write full-length uncompressed intermediate video files to disk.

---

## 2. System Topology

```
+-----------------------------------------------------------------------+
|  User Browser / Local App UI  (http://127.0.0.1:8420)                 |
|  - Waveform + Red/Green Silence Regions + Audio Scrub Preview         |
|  - Cut Controls (dB floor, min silence, pre/post padding, crossfade)  |
|  - Transcript Editor + Live HTML Pop-Up Caption Preview               |
+-----------------------------------+-----------------------------------+
                                    | HTTP REST + WebSocket
                                    v
+-----------------------------------------------------------------------+
|  SilenceCut Local Engine (Python 3.11+ / FastAPI, 127.0.0.1:8420)     |
|  1. Job Queue & Resource Mutex (1 heavy AI/DSP job at a time)         |
|  2. Audio Extractor (ffmpeg -> 16 kHz mono WAV in /tmp, auto-purged)  |
|  3. Hybrid Silence Engine (Silero VAD + RMS dBFS + Hysteresis)        |
|  4. Local ASR Engine (mlx-whisper small / large-v3-turbo-4bit, Metal) |
|  5. Resolve Command Queue (/bridge/poll & /bridge/result)             |
+-----------------------------------+-----------------------------------+
                                    ^ Long-poll HTTP (127.0.0.1:8420)
                                    | (Runs INSIDE Resolve Free!)
+-----------------------------------+-----------------------------------+
|  DaVinci Resolve 21.2.0 Free Edition                                  |
|  +------------------------------------------------------------------+ |
|  | Internal Bridge (Fusion/Scripts/Utility/SilenceCut.py or .lua)   | |
|  |  - Reads Project, FPS, TimelineItems, MediaPoolItem File Paths   | |
|  |  - Builds <Name>_SilenceCut via MediaPool.AppendToTimeline       | |
|  |  - Places SilenceCutPopUp OGraf clips onto Track V2              | |
|  +------------------------------------------------------------------+ |
|  +------------------------------------------------------------------+ |
|  | OGraf Template (Fusion/Templates/Edit/Titles/OGraf/SilenceCutPopUp)| |
|  |  - WKWebView non-real-time deterministic goToTime(ms) renderer    | |
|  |  - Word pop-up spring scale + active-word highlight + box/stroke | |
|  +------------------------------------------------------------------+ |
+-----------------------------------------------------------------------+
```

---

## 3. Why This Beats AutoCut (`v4.60.55`)

| Dimension | AutoCut `v4.60.55` | SilenceCut Design |
| :--- | :--- | :--- |
| **UI & Auth** | Remote `front.static.autocut.com`, account/subscription | 100% local `127.0.0.1:8420`, zero login, zero subscription |
| **Transcription** | Cloud Deepgram API (network upload, usage limits) | Local `mlx-whisper` on Apple M2 Metal GPU (private, free, offline) |
| **Silence Detection** | Simple dBFS threshold + aggressiveness | Hybrid **Silero Neural VAD + RMS dBFS floor + hysteresis padding** |
| **Timeline Cut** | Render WAV (`AutoCutRender.xml`) + controller splice | Direct `ffmpeg` read on source media + `MediaPool.AppendToTimeline` (or optional bounce for compound clips) |
| **Pop-Up Captions** | Proprietary C++ OpenFX + WebView (`AutoCutCaptions.ofx.bundle`) | Native Resolve `21.2` **OGraf** HTML Template (`WKWebView`) — zero C++ build |
| **Installer** | `.dmg` + `/Library/OFX/Plugins` + obfuscated Lua | One per-user `install.sh` (no admin, no `.dmg`, no obfuscation) |

---

## 4. Detailed Module Designs

### Module A: Resolve Internal Bridge (`resolve_bridge/`)

**Constraint:** Resolve Free blocks external `fusionscript` IPC.
**Solution:** User triggers `Workspace → Scripts → Utility → SilenceCut` once per Resolve session (or optionally on demand).
- **Preferred runtime:** Resolve `21.2` ships embedded Python `3.14` where `import DaVinciResolveScript` and `resolve` / `fusion` globals work out-of-box (`Developer/Scripting/README.md`). Using Python `3.14` stdlib (`urllib.request`, `json`, `threading`) avoids bundling compiled LuaSocket `.so` binaries.
- **Fallback runtime:** If Resolve Free's menu disables background `.py` threads or blocks UI while waiting, mirror AutoCut's `app:RunScript(...)` pattern (`davinciResidentScripts.utils.ts`) using `SilenceCut.lua` to launch an isolated non-blocking script context.
- **Bridge Loop Protocol:**
  1. Register session with `POST http://127.0.0.1:8420/bridge/register` (Resolve version, project name, active timeline name, FPS).
  2. Long-poll `GET http://127.0.0.1:8420/bridge/next-command?timeout=25`.
  3. Execute command (`get_timeline_snapshot`, `create_cut_timeline`, `insert_captions`, `export_audio_fallback`) on Resolve API.
  4. Post result to `POST http://127.0.0.1:8420/bridge/result`.

### Module B: Silence Removal DSP Formula (`backend/core/silence.py`)

**Inputs:**
- Source clip media file path(s) + source `[clip_in_frame, clip_out_frame]` + `fps` (`24`, `25`, `29.97`, `30`, `50`, `60`).
- User parameters:
  - `noise_floor_db`: `-42.0` to `-20.0` (default `-36.0` dBFS, or `auto` = 10th-percentile noise floor + `6 dB`).
  - `vad_threshold`: `0.25` to `0.75` (default `0.45`).
  - `min_silence_ms`: `150` to `2000` (default `300 ms`).
  - `min_speech_ms`: `80` to `1000` (default `180 ms`).
  - `margin_before_ms`: `0` to `500` (default `100 ms`).
  - `margin_after_ms`: `0` to `500` (default `150 ms`).
  - `crossfade_frames`: `0` to `12` (default `0`; optional subtle crossfade at cut boundaries).

**Algorithm:**
1. **Audio Extraction:** `ffmpeg -vn -ac 1 -ar 16000 -f f32le` (or `s16le` WAV in `/tmp/silencecut/<job_id>/`). If user timeline contains compound/nested timelines or Resolve effects that alter audio timing, fallback to Resolve's WAV bounce preset.
2. **Frame-Window Analysis (`30 ms` hop = `480` samples @ `16 kHz`):**
   - Compute `rms_db[i] = 20 * log10(rms(frame[i]) + 1e-9)`.
   - Compute `p_speech[i] = silero_vad(frame[i])`.
   - Frame is active speech iff `(p_speech[i] >= vad_threshold) AND (rms_db[i] >= noise_floor_db)`.
3. **Morphological Cleanup (Hysteresis):**
   - **Fill short silences:** Any inactive gap `< min_silence_ms` between two active runs becomes active (preserves natural micro-pauses inside phrases).
   - **Drop false triggers:** Any active run `< min_speech_ms` becomes inactive (drops mic taps / clicks).
   - **Expand margins:** Expand each kept interval `[s, e]` to `[max(0, s - margin_before), min(dur, e + margin_after)]`, then merge overlapping/adjacent intervals.
4. **Frame-Exact Timeline Mapping:**
   - Convert `[t_start, t_end]` → `startFrame = floor(t_start * fps)`, `endFrame = ceil(t_end * fps)` (clamped within source clip bounds and offset by `LeftOffset` / source start).
   - Drop segments with `endFrame - startFrame < 2` frames.
5. **Stack on New Timeline:**
   - `timeline = mediaPool.CreateEmptyTimeline(new_name)`
   - `mediaPool.AppendToTimeline(clip_infos)` — stacks linked video + audio segments sequentially with zero gaps.

### Module C: Pop-Up Captions (`backend/core/transcribe.py` + `ograf/SilenceCutPopUp/`)

1. **Post-Cut Alignment Advantage:**
   - Default workflow runs transcription **after** Silence Removal on the new `<Name>_SilenceCut` timeline (or directly on kept segments concatenated in memory).
   - Why? Transcribing only kept speech cuts transcription time by 30–60% and guarantees zero drift between audio cuts and caption timestamps!
2. **Model Sizing (16 GB M2 Safe):**
   - Default: `mlx-community/whisper-small-mlx` (~500 MB RAM) or `mlx-community/whisper-large-v3-turbo-q4` (~1.0 GB RAM).
   - Extract `words = [{word, start_ms, end_ms, confidence}]`.
   - **Immediate Cleanup:** `del model; gc.collect(); mx.metal.clear_cache()` immediately after returning words.
3. **Smart Pop-Up Chunking:**
   - Configurable: `max_words_per_cue` (`1–5`, default `3`), `max_chars_per_cue` (`18–32`), `max_pause_gap_ms` (`350 ms`).
   - Breaks cleanly on punctuation (`.`, `,`, `?`, `!`) and long gaps.
   - User can edit spelling, merge/split cues, and preview animation in the web UI before touching Resolve.
4. **Native Resolve `21.2` OGraf Rendering (`SilenceCutPopUp`):**
   - Manifest (`manifest.ograf.json`):
     - `"supportsRealTime": false, "supportsNonRealTime": true`
     - `"v_bmd": { "duration": 2 }`
     - Properties (`<= 20` limit): `captionPayload` (JSON string of words + relative `[startMs, endMs]`), `fontFamily`, `fontSize`, `baseColor` (`color-rrggbb`), `highlightColor` (`color-rrggbb`), `strokeColor`, `strokeWidth`, `boxEnabled`, `boxColor` (`color-rrggbbaa`), `yPercent`, `popIntensity`, `uppercase`.
   - Web Component (`SilenceCutPopUp.js`):
     - `goToTime({ timestamp })` computes pure deterministic frame state `_setFrame(timestamp)`:
       - Finds active word `w` where `w.startMs <= timestamp <= w.endMs`.
       - Computes pop-up spring scale on word activation (`t = clamp((timestamp - w.startMs) / 90, 0, 1)`: overshoot cubic `0.78 -> 1.10 -> 1.0`).
       - Highlights active word (`highlightColor`), optionally scales active word slightly larger (`1.12x`), renders crisp text stroke / optional rounded pill box.
     - Zero `setTimeout` / `requestAnimationFrame` / CSS animation `.play()` — 100% scrub-safe and export-safe!

---

## 5. MacBook Health, RAM & SSD Protection Rules

1. **Global Heavy-Job Mutex (`asyncio.Lock`):** Only one VAD or Whisper job may execute at any time.
2. **Audio Stream Budget:** Extract `16 kHz` mono PCM (`~1.92 MB/min`) to `/tmp/silencecut/<job_id>/audio.wav`. Delete `/tmp/silencecut/<job_id>/` inside a `finally:` block or via TTL janitor (`> 2 hours`).
3. **Model Cache Budget:** Pin **one** active Whisper model in `~/.cache/huggingface` (~500 MB–1 GB). Warn user in UI before downloading an additional model.
4. **Swap Guard:** Check `psutil.virtual_memory().available` before starting `mlx-whisper`; if `< 2.5 GB` free RAM, warn user or automatically step down to `small` / `base` model.
5. **v2 Extensibility Interfaces:**
   - `PipelineStep` protocol so future v2 modules (`auto_zoom`, `retake_remover`, `auto_reframe`, `broll_suggester`) plug into the same timeline snapshot + command queue without rewriting the Resolve bridge.
