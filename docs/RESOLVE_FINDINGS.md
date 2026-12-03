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

## 2. OpenFX + Hidden Comp Bridge Architecture (Verified)

- `app:NewComp(true, false, true)` succeeds silently in Resolve Free `21.2.0`.
- `comp:AddTool("ofx.com.autocut.davinci.bridge")` returned **`true`** (Fusion registers OpenFX plugins under lowercase `ofx.<kPluginIdentifier>`!).
- Resolve's `Developer/OpenFX/` SDK (`OpenFX-1.4` + `Support` + `clang++ 21.0.0` `arm64`) is present on disk, enabling a pure C++ `SilenceCutBridge.ofx.bundle` using POSIX sockets to talk to `127.0.0.1:8420` from inside Resolve Free.

---

## 3. `MediaPool.AppendToTimeline` Cut & Stack Findings (Verified)

Tested on `Timeline 1` (`timelineFrameRate = 24`) with clip `VID_20261107_145343.mp4` (`mpi_fps = 29.97`, `frames = 311`):
- `v0:GetStart() = 86400`, `GetEnd() = 86500` (in **timeline FPS `24`**; `86400` = `01:00:00:00`).
- `v0:GetSourceStartFrame() = 111`, `GetSourceEndFrame() = 235` (in **clip native FPS `29.97`**).
- Calling `mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = 111, endFrame = 133 }, { mediaPoolItem = mpi, startFrame = 159, endFrame = 181 } })` produced:
  - `V1[86400..86418 src=111..133]` and `A1[86400..86418 src=111..133]`
  - `V2[86418..86436 src=159..181]` and `A2[86418..86436 src=159..181]`
  - **Both linked video and audio were cut and stacked back-to-back with zero gaps.**
- **CRITICAL FPS RULE:** `startFrame` / `endFrame` passed to `AppendToTimeline` are in **each clip's native `FPS` (`mpi:GetClipProperty()["FPS"]`)**, NOT the timeline's FPS.
- Multi-clip timelines (`orig_v1_count = 4`, `orig_a1_count = 12`) must iterate **every** timeline item across `V1..Vn` and `A1..An`.
- Note: `mpi:GetClipProperty("File Path")` can return no value if queried with 0-arg vs key on some items; prefer `local props = mpi:GetClipProperty(); local path = props and props["File Path"]`.

---

## 4. OGraf Pop-Up Captions Insertion & Parameter Mapping (Verified)

- `InsertTitleIntoTimeline` / `InsertFusionTitleIntoTimeline` returned `nil` for custom OGraf template names.
- **`MediaPool.ImportMedia({ "/path/to/SilenceCutPopUp.ograf" })` + `MediaPool.AppendToTimeline({ { mediaPoolItem = mpi, trackIndex = 2, recordFrame = ... } })` SUCCEEDED (`imported=1`, `appended=1`)!**
- The resulting timeline item exposes a Fusion comp (`GetFusionCompCount() == 1`) containing `Template:OGrafLoader` and `MediaOut1:MediaOut`.
- `OGrafLoader` exposes positional dynamic inputs (`0..19`):
  - `DynParamText0..19` (`Text`)
  - `DynParamNum0..19` (`Number`)
  - `DynParamCheck0..19` (`Number`/Checkbox)
  - `DynParamCombo0..19` (`Number`/Combo)
  - `DynParamColor0_R`, `_G`, `_B`, `_A` .. `19` (`Number`)
  - Plus `TemplatePath`, `GlobalIn`, `GlobalOut`, `TrimIn`, `TrimOut`, `ScheduledActions`.
