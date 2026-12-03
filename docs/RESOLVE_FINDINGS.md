# DaVinci Resolve `21.2.0` Free Edition — Verified Phase 0 Findings

**Tested Environment:**
- **Product:** `DaVinci Resolve` `21.2.0.5` (Free Edition)
- **OS:** macOS `27.2.1` (`arm64` Apple Silicon)
- **Date:** `2026-12-03`

---

## 1. Scripting & Sandbox Restrictions (Verified)

1. **External Scripting Blocked:**
   - Both `ResolvePython -c "import DaVinciResolveScript as d; d.scriptapp('Resolve')"` and `fuscript -l lua -x "bmd.scriptapp('Resolve')"` returned `None` / `nil`.
2. **Menu Scripts (`Workspace → Scripts`) Rules:**
   - Scripts placed under `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/` appear **directly** under `Workspace → Scripts` (no `Utility` submenu in the UI).
   - **`.py` scripts are NOT listed** in Resolve Free `21.2.0`'s `Workspace → Scripts` menu — **only `.lua` scripts appear and execute**.
3. **Lua Sandbox Inside Resolve Free `21.2.0`:**
   - `resolve`, `Resolve()`, `fusion`, `fu`, `bmd` are available (`userdata`/`table`/`function`).
   - **Blocked (`nil`):** `io`, `os.execute`, `loadfile`, `dofile`, `require` (cannot `require("ffi")` or `require("io")`).
   - **Available:** `os.getenv`, `loadstring`, `load`, `bmd.fileexists`, `bmd.direxists`, `bmd.gettime`, `bmd.wait`, `bmd.readstring`, `bmd.writestring`, `app:SetData` / `app:GetData`, `app:NewComp(true, false, true)` (hidden Fusion comp), `app:GetRegList(CT_Tool)`.
4. **Studio Paywall Trigger (Avoid!):**
   - Calling `app.UIManager` / `bmd.UIDispatcher` logs `Fusion UIManager feature is not supported in DaVinci Resolve` and displays the Studio purchase modal.
   - **Rule:** Never call `UIManager` or `UIDispatcher` in SilenceCut Lua scripts. All UI lives in our local web browser (`http://127.0.0.1:8420`).

---

## 2. Bridge Architecture Implication

Because Lua inside Resolve Free `21.2.0` has `io == nil`, `os.execute == nil`, and `require == nil`:
- SilenceCut uses the **same clean OpenFX + Hidden Comp bridge architecture** verified in Resolve's `Developer/OpenFX/` SDK (`OpenFX-1.4` + `Support` + `clang++ 21.0.0` `arm64`):
  1. `SilenceCutBridge.ofx.bundle` (tiny open-source C++ OpenFX Generator plugin using POSIX sockets to `127.0.0.1:8420`).
  2. `SilenceCut.lua` inside `Fusion/Scripts/Utility/` spawns a hidden Fusion comp (`app:NewComp(true, false, true)`), adds the `SilenceCutBridge` OFX tool, and exchanges JSON commands/responses via Fusion tool inputs (`SetInput` / `GetInput`).

---

## 3. `MediaPool.AppendToTimeline` Cut & Stack Findings (Verified)

Tested on `Timeline 1` (`timelineFrameRate = 24`) with clip `VID_20261107_145343.mp4` (`mpi_fps = 29.97`, `frames = 311`):
- `v0:GetStart() = 86400`, `GetEnd() = 86500` (in **timeline FPS `24`**; `86400` = `01:00:00:00`).
- `v0:GetSourceStartFrame() = 111`, `GetSourceEndFrame() = 235` (in **clip native FPS `29.97`**!).
- Calling `mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = 111, endFrame = 133 }, { mediaPoolItem = mpi, startFrame = 159, endFrame = 181 } })` produced:
  - `V1[86400..86418 src=111..133]` and `A1[86400..86418 src=111..133]`
  - `V2[86418..86436 src=159..181]` and `A2[86418..86436 src=159..181]`
  - **Both linked video and audio were cut and stacked back-to-back with zero gaps.**
- **CRITICAL FPS RULE:** `startFrame` / `endFrame` passed to `AppendToTimeline` are in **each clip's native `FPS` (`mpi:GetClipProperty()["FPS"]`)**, NOT the timeline's FPS! Converting `[t_start, t_end]` audio seconds to Resolve subclip frames MUST multiply by `clip_fps` (`29.97` here), not `timeline_fps` (`24`).
- Multi-clip timelines (`orig_v1_count = 4`, `orig_a1_count = 12`) must iterate **every** timeline item across `V1..Vn` and `A1..An`, not only `v_items[1]`.

---

## 4. OGraf Pop-Up Captions Findings (Pending Part 3B Verification)

- `GetRegList(CT_Tool)` confirmed **`OGrafLoader`** is registered inside Resolve `21.2.0` Free.
- First test with `SilenceCutSmokePopUp` nested in `Titles/OGraf/SilenceCutSmokePopUp/` returned `nil` for `InsertTitleIntoTimeline("SilenceCut Smoke PopUp")` and `InsertFusionTitleIntoTimeline("SilenceCut Smoke PopUp")`.
- `06-Packaging-and-Installation.md` places files directly under `Titles/OGraf/` (or `.ograf` ZIP) — Part 3B tests flat placement, `MediaPool.ImportMedia(".ograf")`, and `Text+` + `OGrafLoader` insertion.
