# SilenceCut — Senior Engineer Handoff & Continuation Guide

Read this file first before writing any code. It captures all verified local discovery from the initial planning session so zero investigation work needs to be repeated.

---

## 1. Current State Summary

- **Code implemented:** None yet (by explicit user instruction: plan & document thoroughly first, build in the next session).
- **Repository initialized:** `/Users/kanchannath/Coding/SilenceCut` (pushed to `https://github.com/kanchan-nath/SilenceCut`).
- **Reverse-engineering & SDK discovery completed:**
  1. Inspected installed **AutoCut `v4.60.55`** (`/Users/kanchannath/Applications/AutoCut.app/Contents/Resources/app-arm64.asar`, `~/Library/Application Support/AutoCut/`, `/Library/OFX/Plugins/AutoCut/`).
  2. Inspected installed **DaVinci Resolve `21.2.0` Free Edition** SDK (`/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/` and `Developer/OGraf HTML Templates/`).
  3. Confirmed user hardware & constraints: MacBook M2, 16 GB RAM, 256 GB SSD (~100 GB free), macOS `27.2.1` (`arm64`), Node `v24.12.0`, Python `3.14`, `ffmpeg` at `/opt/homebrew/bin/ffmpeg`.

---

## 2. Verified Facts From Discovery (Do Not Re-Probe)

### A. How AutoCut `v4.60.55` Works on This Mac
- **No external Resolve Studio IPC:** AutoCut works on Resolve Free because it drops an internal Lua loader at `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/AutoCut.lua`.
- **Resident worker pattern:** `davinciResidentScripts.utils.ts` (extracted from `app-arm64.asar` source maps) spawns a dedicated non-blocking Resolve script context using `app:RunScript(...)` instead of `Execute`, storing session state via `app:SetData(...)` in `Fusion.prefs` so it never blocks Resolve's UI executor.
- **Audio extraction:** AutoCut installs a Resolve render preset `AutoCutRender.xml` (`wav` + `lpcm`, `48 kHz`, `24-bit`) and also bundles `ffmpeg`/`ffprobe`/`AutoCutNative` under `~/Library/Application Support/AutoCut/native-system/production/1.17.0/mac-universal/`.
- **Captions:** AutoCut uses an OpenFX plugin (`AutoCutCaptions.ofx.bundle`, `runtimeVersion: "autocaptions-html-2.0.0"`) wrapping a WebView HTML renderer (`HTML_NATIVE_LICENSES.txt`) rather than `Text+`.
- **Cloud dependency:** AutoCut loads its UI from `https://front.static.autocut.com` and transcribes via cloud Deepgram (`transcriptionProvider: "deepgram"` in `autocut_data.json`).

### B. What DaVinci Resolve `21.2.0` Free Edition Gives Us Natively
- **External scripting restriction:** External process scripting (`DaVinciResolveScript.scriptapp("Resolve")` from Terminal/external Python) requires DaVinci Resolve Studio. **Do NOT design SilenceCut around external `scriptapp("Resolve")` IPC** — it will fail on Free Edition.
- **Internal scripting works on Free Edition:** Scripts placed in `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/` run **inside** Resolve via `Workspace → Scripts → Utility → ...` with `resolve`, `fusion`/`fu`, and `bmd` pre-injected. Resolve `21.1+` also ships an embedded Python `3.14` (`ResolvePython`) where `import DaVinciResolveScript` works out-of-box (note: `pip` is not supported inside `ResolvePython`).
- **New `21.1.2 / 21.2` Timeline APIs verified in `DaVinciResolveScript.pyi`:**
  - `MediaPool.AppendToTimeline(clipInfos: list[AppendClipInfo]) -> list[TimelineItem]` (`startFrame`, `endFrame`, `mediaPoolItem`, `mediaType`, `trackIndex`, `recordFrame`).
  - `MediaPool.CreateEmptyTimeline(name, timecode=None)`.
  - `Timeline.DeleteGaps()`, `Timeline.MoveItems(...)`, `TimelineItem.SetLeftOffset` / `SetRightOffset`.
  - `TimelineItem.RippleDeleteSilence(RemoveSilenceOptions)` (threshold dB, `preHead` frames, `postTail` frames, `minimumToStrip` frames, `crossFadeAudio` bool).
  - `Timeline.InsertTitleIntoTimeline(titleName)` / `InsertFusionTitleIntoTimeline(titleName)`.
- **Native `OGraf` HTML Templates in Resolve `21.2`:**
  - Located in `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Templates/Edit/Titles/OGraf/`.
  - Rendered via macOS `WKWebView` inside Fusion's `OGrafLoader`.
  - Must set `"supportsRealTime": false, "supportsNonRealTime": true` in `.ograf.json`.
  - Must implement deterministic `goToTime(time)` + `setActionsSchedule()` (no timers, no CSS `.play()`, pure timestamp-driven `_setFrame(seconds)`).
  - Max 20 schema properties → pass structured word-level JSON inside a single `string` property (`captionPayload`) + style controls (font size slider, primary color `color-rrggbb`, highlight color `color-rrggbb`, box toggle, Y-position slider).
  - Validate with `/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/OGraf HTML Templates/Scripts/lint-ograf.py` and package with `prepare-drfx.py` if needed.

### C. Note on `rea-agents` & Node.js
- `npx -y rea-agents@latest` (`7.0.0`) requires Node `>=24.22.1` (or `^22.23.4` / `>=26.12.1`); machine currently has `v24.12.0`.
- **Decision:** Keep Node at `v24.12.0`. Do not upgrade Node unless native Mach-O binary decompilation is needed later.

---

## 3. Unverified Items — MUST Run Phase 0 Smoke Test First

Before writing the full app, the next agent **must** run a 15-minute **Phase 0 Resolve Free Verification** with the user opening DaVinci Resolve Free:

1. **Verify Internal Script → Local HTTP/Socket Bridge in Resolve Free:**
   - Test a minimal `Utility` script (`Python` or `Lua` via `bmd.RunScript` / Resolve `LuaJIT` + `luasocket` or Resolve's embedded `Python 3.14` `urllib.request` / `http.client`!) polling `http://127.0.0.1:8420/bridge/next-command`.
   - *Senior tip:* Prefer **internal Python 3.14 script** (`SilenceCut_Bridge.py` in `Fusion/Scripts/Utility/`) if Resolve Free's `Scripts/Utility/*.py` runs cleanly using Resolve's built-in Python 3.14 (`urllib.request`, `json`, `threading` are all in stdlib — zero third-party Lua socket dependencies needed!). Verify whether `Workspace → Scripts → Utility` executes `.py` scripts on Free Edition and keeps a non-blocking background worker alive or triggers cleanly.
2. **Verify `MediaPool.AppendToTimeline` frame-range accuracy on Resolve Free:**
   - Confirm `startFrame` / `endFrame` behavior for both `24 fps` and `29.97 / 30 fps` clips (whether `startFrame` is 0-based relative to source file or clip `Start` frame / timecode!).
3. **Verify Programmatic Placement & Parameter Injection for OGraf Titles:**
   - Test inserting `SilenceCutPopUp` OGraf template via `timeline.InsertTitleIntoTimeline("SilenceCutPopUp")` (or `mediaPool.AppendToTimeline`) at exact `recordFrame` + `trackIndex = 2`, AND verify whether `timelineItem.GetFusionCompByIndex(1)` allows setting `OGrafLoader` tool inputs (`captionPayload`, colors, etc.) OR whether `.fcpxml` import is cleaner/faster for batch placing 200+ OGraf caption clips!
   - *Fallback ready:* If `InsertTitleIntoTimeline` does not expose OGraf `captionPayload` via Fusion Comp scripting in Resolve Free, check `.fcpxml` / Resolve timeline XML or Fusion `Text+` macro (`CharacterLevelStyling`) via `GetFusionCompByIndex(1)`.

---

## 4. Ordered Execution Phases for Next Agent

1. **Phase 0 — Resolve Free API Smoke Tests (`tests/resolve_smoke/`)**
   - Validate bridge transport (Resolve Python `3.14` internal script vs Lua), `AppendToTimeline` frame indexing, and OGraf `InsertTitleIntoTimeline` + property injection.
   - Lock any findings into `docs/RESOLVE_FINDINGS.md`.
2. **Phase 1 — Core Audio DSP & Silence Removal Engine (`backend/core/silence.py`)**
   - `ffmpeg` `16 kHz` mono extraction to `/tmp/silencecut/<job_id>/audio.wav`.
   - `silero-vad` + RMS dBFS noise gate + hysteresis (`min_silence_ms`, `min_speech_ms`, `margin_before_ms`, `margin_after_ms`).
   - Unit tests with synthetic WAV fixtures (speech + silence + clicks + room noise).
   - Wire to Resolve Bridge (`cut_and_stack_timeline`).
3. **Phase 2 — Local Transcription & OGraf Pop-Up Caption Engine (`backend/core/transcribe.py` + `ograf/SilenceCutPopUp/`)**
   - `mlx-whisper` runner with strict load → transcribe → `mx.metal.clear_cache()` + `gc.collect()` lifecycle.
   - Phrase chunker (`max_words`, `max_chars`, `max_gap_s`, punctuation breaks).
   - Build `SilenceCutPopUp` OGraf Web Component, validate with Resolve's `lint-ograf.py`.
   - Wire `apply_captions` to Track `V2`.
4. **Phase 3 — Interactive Local Web UI (`frontend/` + FastAPI WebSocket)**
   - Waveform + kept/cut region viewer (`wavesurfer.js` or custom Canvas).
   - Live parameter sliders (`noiseLevel`, `minSilenceMs`, `marginBeforeMs`, `marginAfterMs`).
   - Interactive transcript + pop-up style previewer.
5. **Phase 4 — One-Click Installer (`scripts/install.sh`) & Packaging**
   - Installs Python venv (`backend/.venv`), symlinks/copies Resolve `Utility` bridge script and `OGraf/SilenceCutPopUp` template, adds macOS desktop launcher (`SilenceCut.command` / optional menu bar app) — **no `.dmg` required**.
