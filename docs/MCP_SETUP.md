# SilenceCut MCP Server Setup (Gemini Desktop / Gemini Tasks)

This local MCP server lets Gemini Desktop and Gemini Tasks directly inspect and edit your open **DaVinci Resolve Free** timeline through SilenceCut (`http://127.0.0.1:8420`) with zero shell-network sandbox friction and zero extra Python packages.

## 1. Prerequisites (Before Running a Gemini Task)

1. Start SilenceCut:
   ```bash
   /Users/kanchannath/Coding/SilenceCut/scripts/SilenceCut.command
   ```
2. Launch DaVinci Resolve Free with the OFX bridge:
   ```bash
   /Users/kanchannath/Coding/SilenceCut/scripts/launch_resolve_with_silencecut.sh
   ```
3. Inside DaVinci Resolve, open your project/timeline and click:
   **`Workspace → Scripts → SilenceCut`** (once per Resolve session).

## 2. Register the MCP Server in Gemini Desktop

Add the following entry to your Gemini Desktop MCP servers configuration:

```json
{
  "mcpServers": {
    "silencecut": {
      "command": "/usr/bin/python3",
      "args": [
        "/Users/kanchannath/Coding/SilenceCut/backend/silencecut_mcp.py"
      ],
      "env": {
        "SILENCECUT_API_URL": "http://127.0.0.1:8420"
      }
    }
  }
}
```

Then **quit and reopen Gemini Desktop** once so it loads the new `silencecut` MCP server (and activates Full Disk Access if you just enabled it).

## 3. Available MCP Tools

- `silencecut_health` — Verify SilenceCut backend + Resolve bridge connection + M2 RAM/disk headroom
- `silencecut_get_timeline` — Inspect active Resolve timeline name, FPS, and Track V1 clips
- `silencecut_get_playhead` — Read Resolve playhead timecode and track counts
- `silencecut_cut_silences` — Analyze and build `<Timeline>_SilenceCut` in Resolve
- `silencecut_add_captions` — Run local `mlx-whisper` + place editable `SilenceCutPopUp` OGraf captions on V2
- `silencecut_auto_sfx` — Detect visual cues + plan + render + place pre-leveled SFX on A2/A3
- `silencecut_place_broll` — Scan local B-roll folder + match JSON manifest + place on V2
- `silencecut_add_marking` — Render 60 fps ProRes 4444 hand-drawn circle/box/underline + scratch SFX on V3/A3
- `silencecut_master_audio` — Scan all audio tracks + level clips + master to `-14 LUFS` + place stems/mix
- `silencecut_api_request` — Call any `/api/...` route (Transitions, Frame & Mask, Dynamic Zoom, Facecam Pro, Auto-BGM, Voice Enhancer)

## 4. Run Tests

```bash
cd /Users/kanchannath/Coding/SilenceCut/backend
.venv/bin/pytest tests/test_mcp_server.py -v
```
