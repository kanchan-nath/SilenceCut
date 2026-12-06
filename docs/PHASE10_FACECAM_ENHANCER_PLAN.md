# Phase 10: Facecam Pro Enhancer (Hybrid Color Page + Low-Light Polish) — Implementation Plan

> **Status:** Planned — awaiting Phase 0 Resolve Free 21.2 Color API probe results (`tests/color_probe_result.json`) before writing production code.
> **Target Platform:** DaVinci Resolve `21.2.0` Free Edition on macOS Apple Silicon (MacBook M2, 16 GB RAM, 256 GB SSD).
> **UI Slot:** Tab 10 (`Facecam Pro`) in `frontend/src/App.tsx`.

---

## 1. Global Constraints & Design Principles

1. **Zero Studio Paywall Triggers:** Never invoke `UIManager`, Resolve Studio-only OFX (Face Refinement, Temporal/Spatial NR, Depth Map, Magic Mask), or DCTL.
2. **Cool M2 Operation:** Frame auditing samples at most **5 frames** downscaled to `640px` wide (~0.3s, < 40 MB RAM). Mode A applies native Resolve GPU nodes with **0 MB disk usage** and **~0% CPU**. Mode B uses Apple Silicon's hardware `videotoolbox` encoder (`hevc_videotoolbox` / `h264_videotoolbox`) so CPU stays cool.
3. **Adaptive to Changing Lighting:** Never rely on a single static LUT. Every analyze run computes live **Luma Histogram**, **White-Balance Cast**, **Sharpness (Laplacian variance)**, and **Noise Floor** on the exact In/Out segment and derives safe, skin-tone-protected CDL (`Slope`, `Offset`, `Power`, `Saturation`) + filter adjustments.
4. **Non-Destructive & Reversible:**
   - **Mode A (Native Color Page):** Creates a named Color Version (`SilenceCut_Original` backup if absent, then applies to `SilenceCut_Facecam`) so the user can toggle/undo cleanly in Resolve's Color Page.
   - **Mode B (Low-Light / Exact In-Out Polish):** Places the enhanced clip on a track above (`V2` / configurable) aligned to the exact In/Out `recordFrame`, leaving `V1` untouched.

---

## 2. File Map (Exact Paths & Single Responsibilities)

### New Files
| File | Responsibility |
| :--- | :--- |
| `resolve/scripts/FacecamColorProbe.lua` | Phase 0 standalone 30-second smoke test for Resolve Free 21.2 Color Page APIs (`GetMarkInOut`, `GetNodeGraph`, `SetCDL`, `ApplyGradeFromDRX`, `AddVersion`). |
| `resolve/grades/facecam_crisp_studio.drx` | 4-node Resolve PowerGrade: Node 1 (Auto CDL WB/Exposure) -> Node 2 (Contrast/Pivot/Skin-Safe Tone) -> Node 3 (Optical Sharpen + Midtone Detail) -> Node 4 (Subtle Subject Vignette). |
| `resolve/grades/facecam_warm_broadcast.drx` | Warm broadcast-studio PowerGrade variant with gentle highlight roll-off and rich midtone clarity. |
| `resolve/grades/facecam_clean_daylight.drx` | Neutral daylight PowerGrade variant tuned for bright/window-lit shots. |
| `resolve/grades/facecam_lowlight_rescue.drx` | Conservative sharpening + shadow-lift PowerGrade variant (avoids amplifying grain when Mode A is used on dim shots). |
| `backend/app/core/facecam_schemas.py` | Pydantic contracts: `FacecamPresetId`, `FacecamMode`, `FacecamOverrides`, `LightingTelemetry`, `ComputedCdl`, `FacecamAnalyzeRequest`, `FacecamAnalyzeResponse`, `FacecamApplyRequest`, `FacecamApplyResponse`. |
| `backend/app/core/facecam_analyzer.py` | Lightweight 5-frame FFmpeg sampler + NumPy telemetry engine (exposure, dynamic range, gray-world/skin-safe WB, Laplacian sharpness, MAD noise floor) + deterministic CDL solver + Mode A/B auto-recommender. |
| `backend/app/core/facecam_engine.py` | Before/After JPEG preview renderer (renders single grabbed frame with exact Mode A/B simulation in < 250ms) + Mode B hardware `videotoolbox` FFmpeg pipeline (`hqdn3d` + `eq` + `colorbalance` + `cas` + subtle `vignette`). |
| `backend/app/api/facecam_routes.py` | FastAPI `/api/facecam/*` endpoints: `GET /presets`, `GET /context` (reads Resolve In/Out + video tracks + overlapping clips), `POST /analyze`, `POST /preview`, `GET /preview/{job_id}/{filename}`, `POST /apply`. |
| `frontend/src/facecamApi.ts` | Typed TypeScript API client for `/api/facecam/*`. |
| `frontend/src/components/FacecamPanel.tsx` | Tab 10 UI: Track + In/Out badge, Lighting Telemetry pills, Mode A / Mode B selector (with auto-recommendation badge), 4 preset cards, fine-tune sliders, interactive Before/After split-slider frame preview, and Apply button. |
| `backend/tests/test_facecam_analyzer.py` | Unit tests for synthetic frames (dark/underexposed, warm yellow cast, cool blue cast, blurry, noisy low-light) verifying telemetry accuracy, CDL clamping, and Mode A vs B routing. |
| `backend/tests/test_facecam_engine.py` | Unit tests verifying FFmpeg filter-graph assembly (`hqdn3d`, `cas`, `eq`, `colorbalance`, `vignette`), VideoToolbox args, and preview JPEG generation. |

### Modified Files
| File | Modification |
| :--- | :--- |
| `resolve/scripts/SilenceCut.lua` | Add 3 bridge actions: `get_facecam_context` (reads `GetMarkInOut()`, video tracks, and overlapping clips), `apply_facecam_color_grade` (Mode A: backup version + `ApplyGradeFromDRX` + `SetCDL` on Node 1), and `apply_facecam_video_overlay` (Mode B: imports rendered `.mov`/`.mp4` into `SilenceCut_Facecam` bin and places at exact In/Out `recordFrame` on target video track). |
| `backend/app/main.py` | Mount `facecam_router` from `app.api.facecam_routes`. |
| `frontend/src/App.tsx` | Add Tab 10 (`facecam`) button and render `<FacecamPanel />`. |

---

## 3. Core Interfaces & Adaptive Lighting Math

### A. Telemetry & Auto-CDL Solver (`facecam_analyzer.py`)
Given 5 sampled RGB frames (`H x W x 3`, float32 `[0, 1]`):
- **Exposure (`luma_mean`, `luma_p5`, `luma_p95`):** Rec.709 luma `Y = 0.2126 R + 0.7152 G + 0.0722 B`.
  - Target comfortable facecam `luma_mean` ≈ `0.48` (middle-gray skin + room balance).
  - If `luma_mean < 0.36` -> `underexposed` -> lift `Power` (gamma) gently (`0.86..0.95`) and `Slope` (`1.05..1.18`), clamped so `luma_p95` never clips `> 0.96`.
  - If `luma_mean > 0.64` -> `overexposed` -> pull `Slope` (`0.88..0.96`) and `Offset` (`-0.03..0.0`).
- **White Balance (`wb_shift_rg`, `wb_shift_bg`):**
  - Compute trimmed channel means (excluding bottom 5% shadows and top 5% speculars) to avoid blown windows or black chairs skewing WB.
  - Apply **50% damping** (partial gray-world) so warm skin tones are preserved while removing harsh yellow tungsten or blue monitor casts:
    - `slope_r = clamp(1.0 + 0.5 * (gray_mean / r_mean - 1.0), 0.88, 1.12)`
    - `slope_g = clamp(1.0 + 0.5 * (gray_mean / g_mean - 1.0), 0.92, 1.08)`
    - `slope_b = clamp(1.0 + 0.5 * (gray_mean / b_mean - 1.0), 0.88, 1.15)`
- **Sharpness (`sharpness_score`):** Mean 3x3 discrete Laplacian variance on luma channel. Low score (`< 0.0012`) boosts sharpening strength (`cas` `0.45..0.65` or selects crisp `.drx` tier).
- **Noise Floor (`noise_floor_est`):** Median Absolute Deviation (MAD) of high-pass residual in the flattest 30% of 8x8 blocks (wall/background).
  - If `noise_floor_est > 0.018` -> sets `recommended_mode = "ffmpeg_lowlight"` (Mode B with `hqdn3d` before `cas`) so sharpening never amplifies grain.
  - Otherwise -> sets `recommended_mode = "resolve_color_page"` (Mode A: 0 MB disk, instant Color Page grade).

### B. Mode B FFmpeg Filter Chain (`facecam_engine.py`)
Executed only when Mode B is selected, sliced cleanly to `[in_sec, out_sec]`:
```text
hqdn3d=luma_spatial=<ls>:chroma_spatial=<cs>:luma_tmp=<lt>:chroma_tmp=<ct>,
eq=brightness=<b_off>:contrast=<c_mul>:gamma=<g_val>:saturation=<sat>,
colorbalance=rm=<rm>:gm=<gm>:bm=<bm>,
cas=strength=<cas_str>,
vignette=angle=<vig_rad>:mode=forward
```
Encoded via `-c:v hevc_videotoolbox -q:v 68 -tag:v hvc1 -pix_fmt yuv420p` (or `-c:v h264_videotoolbox -b:v 18M` fallback) with `-an` (video only, so `A1` voiceover stays untouched!).

---

## 4. Bite-Sized Execution Tasks (TDD)

- **Task 0 — Phase 0 Resolve Free Smoke Test (Live Verification)**
  - Run `resolve/scripts/FacecamColorProbe.lua` inside DaVinci Resolve 21.2 Free with a facecam clip on `V1` and In/Out points marked.
  - Inspect `tests/color_probe_result.json` to confirm `GetMarkInOut`, `GetNodeGraph`, `SetCDL`, `AddVersion`, and `ApplyGradeFromDRX` behavior.
  - Record findings in `docs/RESOLVE_FINDINGS.md`. (If `ApplyGradeFromDRX` is Studio-gated, automatically pivot Mode A to `SetCDL` + bundled `.cube` LUTs + Fusion sharpening node or default to Mode B!).

- **Task 1 — Schemas & Adaptive Lighting Analyzer (TDD)**
  - Write failing tests in `backend/tests/test_facecam_analyzer.py` using synthetic NumPy test images (dark, warm cast, cool cast, noisy, blurry).
  - Verify `pytest backend/tests/test_facecam_analyzer.py` fails.
  - Implement `backend/app/core/facecam_schemas.py` and `backend/app/core/facecam_analyzer.py`.
  - Verify all tests pass.

- **Task 2 — Preview Renderer & Mode B VideoToolbox Engine (TDD)**
  - Write failing tests in `backend/tests/test_facecam_engine.py` testing filter string generation, clamping, and single-frame before/after JPEG preview rendering on a 1-second synthetic FFmpeg test clip.
  - Verify fail -> implement `backend/app/core/facecam_engine.py` -> verify pass.

- **Task 3 — Bundled `.drx` PowerGrades / `.cube` Assets**
  - Create and validate the 4 preset assets under `resolve/grades/` (using Resolve's own exported `.drx` baseline from your facecam so the schema matches Resolve 21.2 bit-for-bit).

- **Task 4 — Resolve Lua Bridge Handlers (`SilenceCut.lua`)**
  - Add `get_facecam_context`, `apply_facecam_color_grade`, and `apply_facecam_video_overlay` to `resolve/scripts/SilenceCut.lua`.
  - Copy updated `SilenceCut.lua` via `scripts/install.sh` and smoke-test live with Resolve.

- **Task 5 — FastAPI Router (`facecam_routes.py` + `main.py`)**
  - Implement `/api/facecam/presets`, `/context`, `/analyze`, `/preview`, and `/apply`.
  - Add route integration tests and verify via `pytest`.

- **Task 6 — Frontend Tab 10 (`facecamApi.ts`, `FacecamPanel.tsx`, `App.tsx`)**
  - Build Before/After interactive split-slider preview, lighting telemetry badges, Mode A/B switch with auto-recommendation, 4 presets, and fine-tune sliders.
  - Run `cd frontend && npm run build` to verify zero TypeScript/Vite errors.

- **Task 7 — End-to-End Live Verification on Your MacBook Facecam**
  - Test both a daylight clip and a dim evening clip in DaVinci Resolve Free 21.2, verify M2 CPU/RAM stays cool, and verify non-destructive undo/re-apply.
