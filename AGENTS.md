# SilenceCut + Video Studio — Agent Operating Guide

SilenceCut is linked as the **DaVinci Resolve Bridge + Audio/Caption/Cut Engine** for `/Users/kanchannath/Coding/video-studio`.

## Mandatory Rules for Every Agent
1. **Non-Destructive Timeline Rule**: NEVER edit or apply B-roll, SFX, captions, zoom, or grades directly onto the user's raw/source DaVinci Resolve timeline.
   - Always call `POST /api/timeline/duplicate` (via `silencecut_api_request` or `push_to_resolve.py`) or `silencecut_cut_silences` to create a **new** timeline first, then perform edits on that new timeline.
2. **Read Learnings First**: Always read `/Users/kanchannath/Coding/video-studio/LEARNINGS.md` before planning B-roll or motion graphics.
3. **Linked Chain Skills** (in `/Users/kanchannath/Coding/video-studio/skills/`):
   - `broll-director/SKILL.md` (Part 1: Resolve snapshot/ASR analysis -> Google Flow `.txt` prompts)
   - `sfx-bgm-architect/SKILL.md` (Foley/SFX/BGM discipline)
   - `iman-gadzhi-editor/SKILL.md` (Part 2: Editorial motion graphics, micro-overlays, screen zooms)

## Key Endpoints & Tools
- Bridge / Resolve API: `http://127.0.0.1:8420`
- Full multi-track timeline inspect (V1..Vn, A1..An, markers): `GET /api/timeline/inspect`
- Duplicate active timeline safely: `POST /api/timeline/duplicate` (`{"suffix": "VS_Edit"}`)
- MCP tools: `silencecut_get_timeline`, `silencecut_transcribe`, `silencecut_cut_silences`, `silencecut_place_broll`, `silencecut_generate_motion_broll`, `silencecut_auto_sfx`, `silencecut_add_captions`, `silencecut_master_audio`, `silencecut_api_request`.
