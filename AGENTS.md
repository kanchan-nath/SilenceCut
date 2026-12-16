# SilenceCut + Video Studio — Agent Operating Guide

SilenceCut is linked as the **DaVinci Resolve Bridge + Audio/Caption/Cut Engine** for `/Users/kanchannath/Coding/video-studio`.

## Mandatory Rules for Every Agent
1. **Version Bump & Top-Corner Badge Rule (EVERY Change / Feature / Bugfix)**:
   - Whenever you implement ANY feature, UI update, bug fix, or backend/Lua change in SilenceCut, you **MUST** bump `version.json` at the repository root (`/Users/kanchannath/Coding/SilenceCut/version.json`):
     - Patch bump (`X.Y.Z` → `X.Y.(Z+1)`) for bug fixes, tweaks, or small UI improvements.
     - Minor bump (`X.Y.Z` → `X.(Y+1).0`) for new features or major capability upgrades.
     - Update `"updated_at"` (`YYYY-MM-DD`) and `"summary"` (concise 1-line description of what changed).
   - Rebuild the frontend (`cd frontend && npm run build`) so the top-corner green/yellow version badge in `frontend/src/App.tsx` immediately reflects the new version (green when UI & backend match; yellow when the backend needs a restart to match the new version).
   - Both the backend (`GET /api/health` via `backend/app/version.py`) and the frontend (`frontend/src/App.tsx`) read directly from `version.json`—never hardcode version strings elsewhere.
2. **Non-Destructive Timeline Rule**: NEVER edit or apply B-roll, SFX, captions, zoom, or grades directly onto the user's raw/source DaVinci Resolve timeline.
   - Always call `POST /api/timeline/duplicate` (via `silencecut_api_request` or `push_to_resolve.py`) or `silencecut_cut_silences` to create a **new** timeline first, then perform edits on that new timeline.
3. **Read Learnings First**: Always read `/Users/kanchannath/Coding/video-studio/LEARNINGS.md` before planning B-roll or motion graphics.
4. **Linked Chain Skills** (in `/Users/kanchannath/Coding/video-studio/skills/`):
   - `broll-director/SKILL.md` (Part 1: Resolve snapshot/ASR analysis -> Google Flow `.txt` prompts)
   - `sfx-bgm-architect/SKILL.md` (Foley/SFX/BGM discipline)
   - `iman-gadzhi-editor/SKILL.md` (Part 2: Editorial motion graphics, micro-overlays, screen zooms)

## Key Endpoints & Tools
- Bridge / Resolve API: `http://127.0.0.1:8420`
- Full multi-track timeline inspect (V1..Vn, A1..An, markers): `GET /api/timeline/inspect`
- Duplicate active timeline safely: `POST /api/timeline/duplicate` (`{"suffix": "VS_Edit"}`)
- MCP tools: `silencecut_get_timeline`, `silencecut_transcribe`, `silencecut_cut_silences`, `silencecut_place_broll`, `silencecut_generate_motion_broll`, `silencecut_auto_sfx`, `silencecut_add_captions`, `silencecut_master_audio`, `silencecut_api_request`.
