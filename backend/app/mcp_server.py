"""Zero-dependency JSON-RPC 2.0 MCP stdio server for SilenceCut + DaVinci Resolve Free.

Exposes SilenceCut's local FastAPI endpoints (default http://127.0.0.1:8420) as clean,
high-level Model Context Protocol (MCP) tools so Gemini Desktop / Gemini Tasks / Claude
can inspect and edit an open DaVinci Resolve timeline directly through SilenceCut's
internal Lua/OFX bridge.

Usage:
    python backend/silencecut_mcp.py
    SILENCECUT_API_URL=http://127.0.0.1:8420 python -m app.mcp_server
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, TextIO

SERVER_NAME = "silencecut"
SERVER_VERSION = "1.0.0"
DEFAULT_API_URL = "http://127.0.0.1:8420"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")


class SilenceCutAPIError(RuntimeError):
    """Raised when the local SilenceCut FastAPI backend is unreachable or returns an error."""

    def __init__(self, message: str, status_code: int | None = None, detail: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class SilenceCutClient:
    """Stdlib-only HTTP client for SilenceCut's local FastAPI server."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout_sec: float = 180.0,
    ) -> None:
        raw_url = (base_url or os.environ.get("SILENCECUT_API_URL") or DEFAULT_API_URL).strip()
        self.base_url = raw_url.rstrip("/")
        self.timeout_sec = float(timeout_sec)

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout_sec: float | None = None,
    ) -> Any:
        if not path.startswith("/"):
            path = "/" + path
        url = f"{self.base_url}{path}"
        data: bytes | None = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url=url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec or self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                if not raw.strip():
                    return {}
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    return {"raw": raw}
        except urllib.error.HTTPError as exc:
            body_text = ""
            try:
                body_text = exc.read().decode("utf-8", errors="replace")
            except Exception:
                body_text = str(exc)
            detail: Any = body_text
            try:
                parsed = json.loads(body_text)
                if isinstance(parsed, dict) and "detail" in parsed:
                    detail = parsed["detail"]
                else:
                    detail = parsed
            except json.JSONDecodeError:
                pass
            raise SilenceCutAPIError(
                f"SilenceCut API {method.upper()} {path} failed (HTTP {exc.code}): {detail}",
                status_code=exc.code,
                detail=detail,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SilenceCutAPIError(
                f"Cannot reach SilenceCut backend at {self.base_url} ({exc}). "
                "Start SilenceCut (./scripts/SilenceCut.command) and ensure Resolve is linked "
                "via Workspace -> Scripts -> SilenceCut.",
                status_code=None,
                detail=str(exc),
            ) from exc

    def get(self, path: str, timeout_sec: float | None = None) -> Any:
        return self.request("GET", path, payload=None, timeout_sec=timeout_sec)

    def post(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout_sec: float | None = None,
    ) -> Any:
        return self.request("POST", path, payload=payload or {}, timeout_sec=timeout_sec)


def _tool_def(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str] | None = None,
    read_only: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required or [],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": not read_only,
            "openWorldHint": False,
        },
    }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    _tool_def(
        name="silencecut_health",
        description=(
            "Check whether the SilenceCut backend is running, check MacBook RAM/disk headroom, "
            "and verify whether DaVinci Resolve Free is currently connected via SilenceCut.lua."
        ),
        properties={},
        read_only=True,
    ),
    _tool_def(
        name="silencecut_get_timeline",
        description=(
            "Fetch the active DaVinci Resolve timeline snapshot (project name, timeline name, "
            "FPS, Track V1 video clip list `items`, and Audio Track 1+ clip list `audio_items` "
            "with track_index, name, file_path, tl_start, tl_end, src_start_frame, src_end_frame)."
        ),
        properties={},
        read_only=True,
    ),
    _tool_def(
        name="silencecut_transcribe",
        description=(
            "Transcribe Audio Track 1 (or any requested audio_track_index) across the full active "
            "DaVinci Resolve timeline (0 to timeline_end) locally via mlx-whisper and return "
            "{text, words: [{word, start, end}], duration_sec}."
        ),
        properties={
            "audio_track_index": {
                "type": "integer",
                "minimum": 1,
                "maximum": 16,
                "description": "Audio track index to transcribe (default 1 = Audio Track 1).",
                "default": 1,
            },
            "model_key": {
                "type": "string",
                "enum": ["tiny", "base", "small", "large-v3-turbo-q4"],
                "default": "small",
            },
            "language": {
                "type": "string",
                "description": "Optional ISO language code (e.g. 'en', 'hi'). Omit for auto-detect.",
            },
            "low_power_mode": {
                "type": "boolean",
                "description": "Enable Cool Mode (lighter GPU/RAM usage on MacBook M2).",
                "default": False,
            },
        },
        read_only=True,
    ),
    _tool_def(
        name="silencecut_get_playhead",
        description=(
            "Read DaVinci Resolve's current playhead timecode, playhead position in seconds, "
            "and current video/audio track counts."
        ),
        properties={},
        read_only=True,
    ),
    _tool_def(
        name="silencecut_cut_silences",
        description=(
            "Analyze the active DaVinci Resolve timeline for dead air using Silero VAD + RMS noise gate "
            "(or Shorts AI word-aligned mode) with full Silence tab parameter control, and optionally build "
            "a new non-destructive cut timeline (<Timeline>_SilenceCut) in Resolve. Call with apply=false first "
            "to inspect effective_noise_floor_db, emotional/breath/filler counts, and pause_decisions before tuning."
        ),
        properties={
            "apply": {
                "type": "boolean",
                "description": "If true (default), immediately build the new cut timeline in DaVinci Resolve. Set false for a dry-run analysis with diagnostics.",
                "default": True,
            },
            "new_timeline_name": {
                "type": "string",
                "description": "Optional name for the new cut timeline in Resolve (defaults to <Timeline>_SilenceCut).",
            },
            "preset": {
                "type": "string",
                "enum": ["shorts_tight", "balanced", "podcast", "custom"],
                "default": "shorts_tight",
            },
            "mode": {
                "type": "string",
                "enum": ["vad_fast", "shorts_ai"],
                "default": "vad_fast",
            },
            "noise_floor_db": {
                "type": "number",
                "minimum": -70.0,
                "maximum": -10.0,
                "default": -36.0,
            },
            "auto_noise_floor": {
                "type": "boolean",
                "description": "Auto-calibrate room noise floor from VAD silence windows.",
                "default": True,
            },
            "vad_threshold": {
                "type": "number",
                "minimum": 0.05,
                "maximum": 0.95,
                "default": 0.55,
            },
            "min_silence_ms": {
                "type": "integer",
                "minimum": 50,
                "maximum": 5000,
                "default": 140,
            },
            "min_speech_ms": {
                "type": "integer",
                "minimum": 30,
                "maximum": 2000,
                "default": 140,
            },
            "margin_before_ms": {
                "type": "integer",
                "minimum": 0,
                "maximum": 1000,
                "default": 35,
            },
            "margin_after_ms": {
                "type": "integer",
                "minimum": 0,
                "maximum": 1000,
                "default": 45,
            },
            "crossfade_frames": {
                "type": "integer",
                "minimum": 0,
                "maximum": 24,
                "default": 0,
            },
            "suppress_breaths": {
                "type": "boolean",
                "default": True,
            },
            "prevent_margin_merge": {
                "type": "boolean",
                "default": True,
            },
            "preserve_emotional_beats": {
                "type": "boolean",
                "default": True,
            },
            "emotional_beat_ms": {
                "type": "integer",
                "minimum": 120,
                "maximum": 600,
                "default": 280,
            },
            "remove_fillers": {
                "type": "boolean",
                "default": True,
            },
            "asr_model_key": {
                "type": "string",
                "enum": ["tiny", "base", "small", "large-v3-turbo-q4"],
                "default": "small",
            },
            "language": {
                "type": "string",
                "description": "Optional ISO language code (e.g. 'en', 'hi') for shorts_ai mode.",
            },
            "max_pause_decisions": {
                "type": "integer",
                "minimum": 0,
                "maximum": 200,
                "description": "Max pause_decisions entries returned in the diagnostic summary (default 40).",
                "default": 40,
            },
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_close_gaps",
        description=(
            "Close all empty gaps on Track V1 + linked A1 in-place on the active DaVinci Resolve timeline "
            "(does not create a new timeline). Ideal after manually deleting repeated/bad takes."
        ),
        properties={},
        read_only=False,
    ),
    _tool_def(
        name="silencecut_add_captions",
        description=(
            "Transcribe the active DaVinci Resolve timeline locally with Apple Silicon mlx-whisper "
            "and place native editable SilenceCutPopUp OGraf pop-up caption clips onto Track V2."
        ),
        properties={
            "apply": {
                "type": "boolean",
                "description": "If true (default), insert OGraf pop-up captions onto Resolve's timeline.",
                "default": True,
            },
            "model_key": {
                "type": "string",
                "enum": ["tiny", "base", "small", "large-v3-turbo-q4"],
                "default": "small",
            },
            "low_power_mode": {
                "type": "boolean",
                "description": "Enable Cool Mode (lighter GPU/RAM usage on MacBook M2).",
                "default": False,
            },
            "language": {
                "type": "string",
                "description": "Optional ISO language code (e.g. 'en', 'hi'). Omit for auto-detect.",
            },
            "track_index": {
                "type": "integer",
                "minimum": 1,
                "maximum": 8,
                "default": 2,
            },
            "style_preset": {
                "type": "string",
                "enum": ["hormozi_pop", "clean_box", "minimal_glow"],
                "default": "hormozi_pop",
            },
            "max_words_per_cue": {
                "type": "integer",
                "minimum": 1,
                "maximum": 8,
                "default": 3,
            },
            "reference_script": {
                "type": "string",
                "description": "Optional spoken script text to improve ASR spelling accuracy.",
            },
            "glossary": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional custom technical terms or names for Whisper priming.",
            },
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_auto_sfx",
        description=(
            "Automatically plan, voice-relative level, and place local sfx_library/ sound effects "
            "(whoosh, pop, click, hit, ui, riser) onto Resolve Tracks A2/A3 using timeline cut boundaries "
            "and optional FFmpeg+NumPy visual scene cues."
        ),
        properties={
            "apply": {
                "type": "boolean",
                "description": "If true (default), render leveled WAVs and place them in DaVinci Resolve.",
                "default": True,
            },
            "density": {
                "type": "string",
                "enum": ["subtle", "balanced", "energetic"],
                "default": "balanced",
            },
            "include_visual_cues": {
                "type": "boolean",
                "description": "Scan timeline source footage for UI popups, flashes, and scene switches.",
                "default": True,
            },
            "global_gain_offset_db": {
                "type": "number",
                "minimum": -24.0,
                "maximum": 12.0,
                "default": 0.0,
            },
            "bin_name": {
                "type": "string",
                "default": "SilenceCut_SFX",
            },
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_place_broll",
        description=(
            "Scan a local folder of B-roll video clips, match them against a JSON timestamp manifest "
            "(either inline JSON text or a local .json file path), and place them onto Resolve Track V2."
        ),
        properties={
            "folder_path": {
                "type": "string",
                "description": "Absolute local macOS folder path containing B-roll video files.",
            },
            "manifest_json": {
                "type": "string",
                "description": "Raw JSON manifest string (or markdown-fenced JSON) listing B-roll start timestamps.",
            },
            "manifest_path": {
                "type": "string",
                "description": "Absolute path to a local .json manifest file (used if manifest_json is omitted).",
            },
            "video_track_index": {
                "type": "integer",
                "minimum": 2,
                "maximum": 12,
                "default": 2,
            },
            "audio_mode": {
                "type": "string",
                "enum": ["mute", "include_sfx"],
                "default": "mute",
            },
            "replace_existing": {
                "type": "boolean",
                "default": False,
            },
            "add_markers": {
                "type": "boolean",
                "default": True,
            },
        },
        required=["folder_path"],
        read_only=False,
    ),
    _tool_def(
        name="silencecut_add_marking",
        description=(
            "Render a 60 fps transparent ProRes 4444 hand-drawn marking (circle, box, or underline) "
            "muxed with pen-scratch audio and place it on Resolve Track V3/A3 at the playhead or given timestamps."
        ),
        properties={
            "style": {
                "type": "string",
                "enum": ["double_ellipse", "single_ellipse", "highlighter_box", "underline_swoosh"],
                "default": "double_ellipse",
            },
            "color_hex": {
                "type": "string",
                "default": "#FF1E1E",
            },
            "timestamps_sec": {
                "type": "array",
                "items": {"type": "number", "minimum": 0.0},
                "description": "Optional list of timeline timestamps in seconds. Omit to place at Resolve's current playhead.",
            },
            "scratch_sound": {
                "type": "string",
                "enum": ["felt_marker", "ballpoint_pen", "chalk_pencil", "none"],
                "default": "felt_marker",
            },
            "total_duration_sec": {
                "type": "number",
                "minimum": 0.6,
                "maximum": 12.0,
                "default": 3.0,
            },
            "video_track_index": {
                "type": "integer",
                "minimum": 1,
                "maximum": 12,
                "default": 3,
            },
            "audio_track_index": {
                "type": "integer",
                "minimum": 1,
                "maximum": 12,
                "default": 3,
            },
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_master_audio",
        description=(
            "Scan all audio tracks on the open DaVinci Resolve timeline (locking Track A1 as untouched Voiceover anchor), "
            "classify Script SFX, Icon/Pop-up SFX, B-Roll SFX, and BGM, level every clip with smooth continuous VO-following ducking, "
            "duplicate the timeline non-destructively (<Name>_AudioMaster), and replace A2+ clips in-place on their exact tracks."
        ),
        properties={
            "apply": {
                "type": "boolean",
                "description": "If true (default), duplicate timeline and apply mastered audio in DaVinci Resolve.",
                "default": True,
            },
            "preset": {
                "type": "string",
                "enum": ["youtube_punchy", "shorts_energetic", "cinematic_story", "podcast_clean", "custom"],
                "default": "youtube_punchy",
            },
            "voiceover_target_lufs": {
                "type": "number",
                "minimum": -24.0,
                "maximum": -9.0,
                "default": -14.0,
            },
            "output_mode": {
                "type": "string",
                "enum": ["in_place_duplicated_timeline", "per_role_stems", "single_master"],
                "default": "in_place_duplicated_timeline",
            },
            "duplicate_timeline": {
                "type": "boolean",
                "default": True,
            },
            "mute_source_tracks": {
                "type": "boolean",
                "default": True,
            },
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_grade_facecam",
        description=(
            "Analyze facecam lighting & skin-tone telemetry on the active DaVinci Resolve track, "
            "compile a 33x33x33 .cube 3D LUT (3-way Color Wheels, Exposure, Temp/Tint, Contrast/Pivot, "
            "Highlights/Shadows, Filmic Roll-Off, Vibrance, Skin Protection, 6-band HSL), and optionally "
            "apply it natively on Resolve's Color Page (Metal GPU, zero re-encode) or Mode B VideoToolbox. "
            "Set apply=false first to inspect lighting telemetry and computed pro_grade before applying."
        ),
        properties={
            "apply": {
                "type": "boolean",
                "description": "If true (default), apply the 3D LUT grade to DaVinci Resolve. Set false to analyze & preview only.",
                "default": True
            },
            "track_index": {
                "type": "integer",
                "minimum": 1,
                "maximum": 16,
                "default": 1
            },
            "preset_id": {
                "type": "string",
                "enum": ["crisp_studio", "warm_broadcast", "clean_daylight", "lowlight_rescue"],
                "default": "crisp_studio"
            },
            "mode": {
                "type": "string",
                "enum": ["auto", "resolve_color_page", "ffmpeg_lowlight"],
                "default": "auto"
            },
            "apply_scope": {
                "type": "string",
                "enum": ["entire_track", "marked_range"],
                "default": "entire_track"
            },
            "auto_lighting": {"type": "boolean", "default": True},
            "per_clip_auto": {
                "type": "boolean",
                "description": "Sample each clip individually and assign a custom per-clip .cube 3D LUT.",
                "default": False
            },
            "use_3d_lut": {"type": "boolean", "default": True},
            "exposure_bias": {"type": "number", "minimum": -0.35, "maximum": 0.35, "default": 0.0},
            "warmth_bias": {"type": "number", "minimum": -0.25, "maximum": 0.25, "default": 0.0},
            "contrast_boost": {"type": "number", "minimum": 0.80, "maximum": 1.35, "default": 1.09},
            "saturation_boost": {"type": "number", "minimum": 0.70, "maximum": 1.45, "default": 1.06},
            "pro_color": {
                "type": "object",
                "description": "Optional ProColorGrade overrides (exposure_ev, temperature, tint, lift/gamma/gain/offset wheels, highlights, shadows, whites, blacks, highlight_rolloff, vibrance, skin_protect, hsl)."
            }
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_master_voice",
        description=(
            "Pull voiceover audio from a DaVinci Resolve audio track (e.g. A1), automatically profile its "
            "acoustics (vocal pitch F0, 50/60 Hz hum, clipping, mouth clicks, room noise floor, mud, "
            "sibilance, dynamic range), apply the full Audacity-class DSP studio chain (Clip Fix, Click "
            "Removal, Hum Notch, FFT Denoise, Gate, 10-Band EQ, Speech Auto-Leveler, De-Esser, Compressor, "
            "3-Band Multiband, Limiter, Two-Pass -14 LUFS), and place the mastered 48 kHz/24-bit WAV onto "
            "Resolve Track A2 (muting the original track non-destructively)."
        ),
        properties={
            "apply": {
                "type": "boolean",
                "description": "If true (default), master and place onto DaVinci Resolve. Set false to extract and auto-profile only.",
                "default": True,
            },
            "source_audio_track": {
                "type": "integer",
                "minimum": 1,
                "maximum": 12,
                "default": 1,
            },
            "target_audio_track": {
                "type": "integer",
                "minimum": 1,
                "maximum": 12,
                "default": 2,
            },
            "preset": {
                "type": "string",
                "enum": ["studio_5k_mic", "crisp_youtube", "warm_podcast", "phone_rescue", "eq_only_manual_noise"],
                "default": "studio_5k_mic",
            },
            "auto_master": {
                "type": "boolean",
                "description": "Auto-detect and tune all Audacity-class DSP settings from the user's voice.",
                "default": True,
            },
            "mute_original_track": {
                "type": "boolean",
                "default": True,
            },
            "timeline_fps": {
                "type": "number",
                "default": 24.0,
            },
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_generate_motion_broll",
        description=(
            "Generate 30 fps H.264 motion-graphic B-roll clips via HyperFrames + GSAP + FFmpeg "
            "(Feature 13: kinetic typography, Feature 14: motion_graphics HUD/3D cards, or "
            "Feature 15: eclipse Swiss/Japanese videographics) from the active DaVinci Resolve "
            "timeline transcript (or custom script_text/words) and place them directly onto "
            "Resolve Track V2 with markers in one call."
        ),
        properties={
            "style": {
                "type": "string",
                "enum": ["kinetic", "motion_graphics", "eclipse"],
                "default": "eclipse",
            },
            "density": {
                "type": "string",
                "enum": ["subtle", "balanced", "dense"],
                "default": "balanced",
            },
            "theme": {
                "type": "string",
                "enum": ["auto", "light", "dark"],
                "default": "auto",
            },
            "aspect_ratio": {
                "type": "string",
                "enum": ["9:16", "16:9", "1:1"],
                "default": "9:16",
            },
            "track_index": {
                "type": "integer",
                "minimum": 1,
                "maximum": 12,
                "default": 2,
            },
            "audio_track_index": {
                "type": "integer",
                "minimum": 1,
                "maximum": 16,
                "description": "Audio track index to transcribe when script_text/words are omitted (default 1 = Audio Track 1).",
                "default": 1,
            },
            "apply": {
                "type": "boolean",
                "description": "If true (default), place rendered clips onto DaVinci Resolve Track V2. Set false to render & preview only.",
                "default": True,
            },
            "add_markers": {
                "type": "boolean",
                "default": True,
            },
            "replace_existing": {
                "type": "boolean",
                "default": False,
            },
            "script_text": {
                "type": "string",
                "description": "Optional script text to bypass Resolve Whisper transcription.",
            },
            "words": {
                "type": "array",
                "description": "Optional timed word list [{word, start, end}] in seconds.",
                "items": {
                    "type": "object",
                    "properties": {
                        "word": {"type": "string"},
                        "start": {"type": "number"},
                        "end": {"type": "number"},
                    },
                    "required": ["word", "start", "end"],
                },
            },
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_clean_project",
        description=(
            "Preview or clean everything in the active DaVinci Resolve project (delete all timelines leaving 0 timelines, "
            "delete all Media Pool clips/bins, clear Deliver render jobs, clear project Resolve CacheClip, delete "
            "project SilenceCut Media, and clear /tmp/silencecut) while keeping all Project Settings and raw footage intact. "
            "Defaults to confirm=false (preview only); pass confirm=true after explicit user approval."
        ),
        properties={
            "confirm": {
                "type": "boolean",
                "description": "Must be true to execute deletion. When false (default), returns a dry-run preview.",
                "default": False,
            },
            "clean_resolve_project": {"type": "boolean", "default": True},
            "clean_project_cache": {"type": "boolean", "default": True},
            "clean_all_resolve_cache": {"type": "boolean", "default": False},
            "clean_project_media": {"type": "boolean", "default": True},
            "clean_shared_media": {"type": "boolean", "default": False},
            "clean_temp_files": {"type": "boolean", "default": True},
        },
        read_only=False,
    ),
    _tool_def(
        name="silencecut_api_request",
        description=(
            "Advanced escape hatch: call any SilenceCut FastAPI endpoint under /api/... "
            "(e.g., /api/transitions/presets, /api/frame-mask/apply, /api/dynamic-zoom/apply, "
            "/api/facecam/apply, /api/bgm/direct, /api/voice/process)."
        ),
        properties={
            "method": {
                "type": "string",
                "enum": ["GET", "POST"],
                "default": "GET",
            },
            "path": {
                "type": "string",
                "description": "FastAPI route path starting with /api/ (e.g. '/api/transitions/cuts').",
            },
            "body": {
                "type": "object",
                "description": "Optional JSON body for POST requests.",
            },
        },
        required=["path"],
        read_only=False,
    ),
]


class SilenceCutMCPServer:
    """MCP JSON-RPC 2.0 dispatcher backed by a SilenceCutClient."""

    def __init__(self, client: SilenceCutClient | None = None) -> None:
        self.client = client or SilenceCutClient()
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "silencecut_health": self._tool_health,
            "silencecut_get_timeline": self._tool_get_timeline,
            "silencecut_transcribe": self._tool_transcribe,
            "silencecut_get_playhead": self._tool_get_playhead,
            "silencecut_cut_silences": self._tool_cut_silences,
            "silencecut_close_gaps": self._tool_close_gaps,
            "silencecut_add_captions": self._tool_add_captions,
            "silencecut_auto_sfx": self._tool_auto_sfx,
            "silencecut_place_broll": self._tool_place_broll,
            "silencecut_add_marking": self._tool_add_marking,
            "silencecut_master_audio": self._tool_master_audio,
            "silencecut_grade_facecam": self._tool_grade_facecam,
            "silencecut_master_voice": self._tool_master_voice,
            "silencecut_generate_motion_broll": self._tool_generate_motion_broll,
            "silencecut_clean_project": self._tool_clean_project,
            "silencecut_api_request": self._tool_api_request,
        }

    # ------------------------------------------------------------------
    # Tool implementations
    # ------------------------------------------------------------------

    def _tool_health(self, _args: dict[str, Any]) -> dict[str, Any]:
        return self.client.get("/api/health", timeout_sec=10.0)

    def _tool_get_timeline(self, _args: dict[str, Any]) -> dict[str, Any]:
        return self.client.get("/api/timeline/snapshot", timeout_sec=30.0)

    def _tool_transcribe(self, args: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "audio_track_index": int(args.get("audio_track_index", 1)),
            "model_key": str(args.get("model_key", "small")),
            "low_power_mode": bool(args.get("low_power_mode", False)),
        }
        if args.get("language"):
            payload["language"] = str(args["language"])
        return self.client.post("/api/transcribe", payload, timeout_sec=300.0)

    def _tool_get_playhead(self, _args: dict[str, Any]) -> dict[str, Any]:
        return self.client.get("/api/markings/playhead", timeout_sec=15.0)

    def _tool_cut_silences(self, args: dict[str, Any]) -> dict[str, Any]:
        apply_flag = bool(args.get("apply", True))
        crossfade_frames = int(args.get("crossfade_frames", 0))
        params: dict[str, Any] = {
            "mode": args.get("mode", "vad_fast"),
            "preset": args.get("preset", "shorts_tight"),
            "noise_floor_db": float(args.get("noise_floor_db", -36.0)),
            "auto_noise_floor": bool(args.get("auto_noise_floor", True)),
            "vad_threshold": float(args.get("vad_threshold", 0.55)),
            "min_silence_ms": int(args.get("min_silence_ms", 140)),
            "min_speech_ms": int(args.get("min_speech_ms", 140)),
            "margin_before_ms": int(args.get("margin_before_ms", 35)),
            "margin_after_ms": int(args.get("margin_after_ms", 45)),
            "crossfade_frames": crossfade_frames,
            "suppress_breaths": bool(args.get("suppress_breaths", True)),
            "prevent_margin_merge": bool(args.get("prevent_margin_merge", True)),
            "preserve_emotional_beats": bool(args.get("preserve_emotional_beats", True)),
            "emotional_beat_ms": int(args.get("emotional_beat_ms", 280)),
            "remove_fillers": bool(args.get("remove_fillers", True)),
            "asr_model_key": str(args.get("asr_model_key", "small")),
            "language": str(args["language"]) if args.get("language") else None,
        }
        analysis = self.client.post(
            "/api/silence/analyze",
            {"source_mode": "resolve_timeline", "params": params},
            timeout_sec=180.0,
        )
        kept_segments = analysis.get("kept_segments") or []
        pause_decisions = analysis.get("pause_decisions") or []
        max_decisions = max(0, min(200, int(args.get("max_pause_decisions", 40))))
        summary: dict[str, Any] = {
            "job_id": analysis.get("job_id"),
            "source_timeline": analysis.get("timeline_name"),
            "fps": analysis.get("fps"),
            "duration_sec": analysis.get("duration_sec"),
            "kept_duration_sec": analysis.get("kept_duration_sec"),
            "removed_silence_sec": analysis.get("removed_silence_sec"),
            "kept_segment_count": len(kept_segments),
            "mode_used": analysis.get("mode_used"),
            "fallback_reason": analysis.get("fallback_reason"),
            "effective_noise_floor_db": analysis.get("effective_noise_floor_db"),
            "emotional_beats_count": analysis.get("emotional_beats_count", 0),
            "breaths_removed_count": analysis.get("breaths_removed_count", 0),
            "fillers_removed_count": analysis.get("fillers_removed_count", 0),
            "pause_decisions_total": len(pause_decisions),
            "pause_decisions": pause_decisions[:max_decisions],
            "params_used": params,
            "applied": False,
        }
        if apply_flag:
            if not kept_segments:
                raise SilenceCutAPIError("Silence analysis produced 0 kept segments; nothing to apply.")
            apply_payload: dict[str, Any] = {
                "timeline_fps": float(analysis.get("fps") or 24.0),
                "kept_segments": kept_segments,
                "crossfade_frames": crossfade_frames,
            }
            if args.get("new_timeline_name"):
                apply_payload["new_timeline_name"] = str(args["new_timeline_name"])
            applied_res = self.client.post("/api/silence/apply", apply_payload, timeout_sec=120.0)
            summary["applied"] = True
            summary["resolve_result"] = applied_res
        return summary

    def _tool_close_gaps(self, _args: dict[str, Any]) -> dict[str, Any]:
        return self.client.post("/api/silence/close-gaps", {}, timeout_sec=120.0)

    def _tool_add_captions(self, args: dict[str, Any]) -> dict[str, Any]:
        apply_flag = bool(args.get("apply", True))
        accuracy: dict[str, Any] = {}
        if args.get("reference_script"):
            accuracy["reference_script"] = str(args["reference_script"])
        if args.get("glossary"):
            accuracy["glossary"] = [str(g) for g in args["glossary"]]

        transcribe_payload: dict[str, Any] = {
            "source_mode": "resolve_timeline",
            "model_key": args.get("model_key", "small"),
            "low_power_mode": bool(args.get("low_power_mode", False)),
            "chunking": {
                "max_words_per_cue": int(args.get("max_words_per_cue", 3)),
            },
            "accuracy": accuracy,
        }
        if args.get("language"):
            transcribe_payload["language"] = str(args["language"])

        tr = self.client.post("/api/captions/transcribe", transcribe_payload, timeout_sec=300.0)
        cues = tr.get("cues") or []
        summary: dict[str, Any] = {
            "job_id": tr.get("job_id"),
            "timeline_name": tr.get("timeline_name"),
            "model_key": tr.get("model_key"),
            "language": tr.get("language"),
            "duration_sec": tr.get("duration_sec"),
            "word_count": len(tr.get("words") or []),
            "cue_count": len(cues),
            "sample_cues": [c.get("text", "") for c in cues[:5]],
            "applied": False,
        }
        if apply_flag:
            if not cues:
                raise SilenceCutAPIError("Transcription returned 0 caption cues; nothing to apply.")
            apply_payload = {
                "cues": cues,
                "style": {"preset": args.get("style_preset", "hormozi_pop")},
                "track_index": int(args.get("track_index", 2)),
                "timeline_fps": float(tr.get("fps") or 24.0),
            }
            applied_res = self.client.post("/api/captions/apply", apply_payload, timeout_sec=180.0)
            summary["applied"] = True
            summary["resolve_result"] = applied_res
        return summary

    def _tool_auto_sfx(self, args: dict[str, Any]) -> dict[str, Any]:
        apply_flag = bool(args.get("apply", True))
        ctx = self.client.post("/api/sfx/resolve-context", {}, timeout_sec=30.0)
        timeline_fps = float(ctx.get("timeline_fps") or 24.0)
        timeline_start_frame = int(ctx.get("timeline_start_frame") or int(round(3600.0 * timeline_fps)))

        visual_cues: list[dict[str, Any]] = []
        if bool(args.get("include_visual_cues", True)):
            file_paths = ctx.get("file_paths") or []
            if file_paths:
                try:
                    vc_res = self.client.post(
                        "/api/sfx/visual-cues",
                        {"file_path": str(file_paths[0])},
                        timeout_sec=90.0,
                    )
                    visual_cues = vc_res.get("cues") or []
                except SilenceCutAPIError:
                    visual_cues = []

        plan_payload = {
            "visual_cues": visual_cues,
            "speech_intervals": ctx.get("speech_intervals") or [],
            "cut_boundaries_sec": ctx.get("cut_boundaries_sec") or [],
            "timeline_fps": timeline_fps,
            "timeline_start_frame": timeline_start_frame,
            "density": args.get("density", "balanced"),
            "global_gain_offset_db": float(args.get("global_gain_offset_db", 0.0)),
        }
        plan = self.client.post("/api/sfx/plan", plan_payload, timeout_sec=60.0)
        cues = plan.get("cues") or []

        summary: dict[str, Any] = {
            "timeline_name": ctx.get("timeline_name"),
            "visual_cues_detected": len(visual_cues),
            "planned_sfx_count": len(cues),
            "applied": False,
        }
        if apply_flag and cues:
            render_payload = {
                "job_id": f"mcp_sfx_{uuid.uuid4().hex[:8]}",
                "cues": cues,
                "timeline_fps": timeline_fps,
                "global_gain_offset_db": float(args.get("global_gain_offset_db", 0.0)),
                "bin_name": str(args.get("bin_name") or "SilenceCut_SFX"),
                "dispatch_to_resolve": True,
            }
            rendered = self.client.post("/api/sfx/render", render_payload, timeout_sec=120.0)
            summary["applied"] = bool(rendered.get("dispatched"))
            summary["rendered_count"] = rendered.get("rendered_count")
            summary["resolve_result"] = rendered.get("bridge_result")
        return summary

    def _tool_place_broll(self, args: dict[str, Any]) -> dict[str, Any]:
        folder_path = str(args.get("folder_path") or "").strip()
        if not folder_path:
            raise SilenceCutAPIError("folder_path is required.")

        raw_json = str(args.get("manifest_json") or "").strip()
        if not raw_json and args.get("manifest_path"):
            mpath = Path(str(args["manifest_path"])).expanduser()
            if not mpath.is_file():
                raise SilenceCutAPIError(f"Manifest file not found: {mpath}")
            raw_json = mpath.read_text(encoding="utf-8-sig")
        if not raw_json:
            raise SilenceCutAPIError("Provide either manifest_json or manifest_path.")

        scan = self.client.post("/api/broll/scan-folder", {"folder_path": folder_path}, timeout_sec=60.0)
        manifest = self.client.post("/api/broll/parse-manifest", {"raw_json": raw_json}, timeout_sec=30.0)
        matched = self.client.post(
            "/api/broll/match",
            {
                "clips": manifest.get("clips") or [],
                "videos": scan.get("videos") or [],
            },
            timeout_sec=30.0,
        )
        matched_clips = [c for c in (matched.get("matched") or []) if c.get("file_path")]
        if not matched_clips:
            raise SilenceCutAPIError("No B-roll clips in the manifest matched videos in folder_path.")

        applied = self.client.post(
            "/api/broll/apply",
            {
                "clips": matched_clips,
                "video_track_index": int(args.get("video_track_index", 2)),
                "audio_mode": args.get("audio_mode", "mute"),
                "replace_existing": bool(args.get("replace_existing", False)),
                "add_markers": bool(args.get("add_markers", True)),
            },
            timeout_sec=120.0,
        )
        return {
            "folder_path": folder_path,
            "videos_found": scan.get("total_videos"),
            "matched_clips": len(matched_clips),
            "dispatched": applied.get("dispatched"),
            "resolve_result": applied.get("bridge_result"),
        }

    def _tool_add_marking(self, args: dict[str, Any]) -> dict[str, Any]:
        timestamps = args.get("timestamps_sec") or []
        placements = [
            {"offset_sec": float(t), "label": f"Marking {idx + 1}"}
            for idx, t in enumerate(timestamps)
        ]
        payload = {
            "settings": {
                "style": args.get("style", "double_ellipse"),
                "color_hex": args.get("color_hex", "#FF1E1E"),
                "scratch_sound": args.get("scratch_sound", "felt_marker"),
                "total_duration_sec": float(args.get("total_duration_sec", 3.0)),
            },
            "placements": placements,
            "use_playhead": len(placements) == 0,
            "dispatch_to_resolve": True,
            "video_track_index": int(args.get("video_track_index", 3)),
            "audio_track_index": int(args.get("audio_track_index", 3)),
        }
        res = self.client.post("/api/markings/render", payload, timeout_sec=120.0)
        return {
            "mov_filename": res.get("mov_filename"),
            "cached": res.get("cached"),
            "duration_sec": res.get("duration_sec"),
            "dispatched": res.get("dispatched"),
            "resolve_result": res.get("bridge_result"),
        }

    def _tool_master_audio(self, args: dict[str, Any]) -> dict[str, Any]:
        apply_flag = bool(args.get("apply", True))
        settings = {
            "preset": args.get("preset", "youtube_punchy"),
            "voiceover_target_lufs": float(args.get("voiceover_target_lufs", -14.0)),
        }
        scan = self.client.post("/api/audio-master/scan", {"settings": settings}, timeout_sec=60.0)
        tracks = scan.get("tracks") or []
        if not tracks:
            raise SilenceCutAPIError("No audio tracks found on the active DaVinci Resolve timeline.")

        rendered = self.client.post(
            "/api/audio-master/render",
            {
                "project_name": scan.get("project_name", ""),
                "timeline_name": scan.get("timeline_name", ""),
                "timeline_fps": float(scan.get("timeline_fps") or 24.0),
                "timeline_duration_sec": float(scan.get("timeline_duration_sec") or 0.0),
                "vo_anchor_lufs": scan.get("vo_anchor_lufs"),
                "tracks": tracks,
                "settings": scan.get("settings") or settings,
            },
            timeout_sec=180.0,
        )
        summary: dict[str, Any] = {
            "job_id": rendered.get("job_id"),
            "timeline_name": rendered.get("timeline_name"),
            "vo_anchor_lufs": rendered.get("vo_anchor_lufs"),
            "total_clips_leveled": rendered.get("total_clips_leveled"),
            "rendered_clip_count": len(rendered.get("rendered_clips") or []),
            "final_mix_lufs": (rendered.get("final_mix") or {}).get("measured_lufs"),
            "final_mix_peak_dbfs": (rendered.get("final_mix") or {}).get("peak_dbfs"),
            "stem_count": len(rendered.get("stems") or []),
            "applied": False,
        }
        if apply_flag:
            source_indices = [
                int(t["track_index"])
                for t in tracks
                if t.get("enabled", True) and t.get("role") != "ignore"
            ]
            applied_res = self.client.post(
                "/api/audio-master/apply",
                {
                    "job_id": rendered["job_id"],
                    "output_mode": args.get("output_mode", "in_place_duplicated_timeline"),
                    "duplicate_timeline": bool(args.get("duplicate_timeline", True)),
                    "mute_source_tracks": bool(args.get("mute_source_tracks", True)),
                    "replace_existing": True,
                    "source_track_indices": source_indices,
                    "rendered_clips": rendered.get("rendered_clips") or [],
                    "stems": rendered.get("stems") or [],
                    "final_mix": rendered.get("final_mix"),
                    "timeline_fps": float(scan.get("timeline_fps") or 24.0),
                },
                timeout_sec=120.0,
            )
            summary["applied"] = bool(applied_res.get("ok"))
            summary["resolve_result"] = applied_res
        return summary

    def _tool_grade_facecam(self, args: dict[str, Any]) -> dict[str, Any]:
        apply_flag = bool(args.get("apply", True))
        track_index = int(args.get("track_index", 1))
        overrides: dict[str, Any] = {
            "preset_id": str(args.get("preset_id", "crisp_studio")),
            "mode": str(args.get("mode", "auto")),
            "auto_lighting": bool(args.get("auto_lighting", True)),
            "use_3d_lut": bool(args.get("use_3d_lut", True)),
            "per_clip_auto": bool(args.get("per_clip_auto", False)),
            "exposure_bias": float(args.get("exposure_bias", 0.0)),
            "warmth_bias": float(args.get("warmth_bias", 0.0)),
            "contrast_boost": float(args.get("contrast_boost", 1.09)),
            "saturation_boost": float(args.get("saturation_boost", 1.06)),
        }
        if isinstance(args.get("pro_color"), dict):
            overrides["pro_color"] = args["pro_color"]

        if not apply_flag:
            return self.client.post(
                "/api/facecam/analyze",
                {
                    "source_mode": "resolve_timeline",
                    "track_index": track_index,
                    "use_mark_in_out": True,
                    "overrides": overrides,
                },
                timeout_sec=120.0,
            )

        return self.client.post(
            "/api/facecam/apply",
            {
                "source_mode": "resolve_timeline",
                "source_track_index": track_index,
                "apply_scope": str(args.get("apply_scope", "entire_track")),
                "use_mark_in_out": True,
                "overrides": overrides,
            },
            timeout_sec=180.0,
        )

    def _tool_master_voice(self, args: dict[str, Any]) -> dict[str, Any]:
        apply_flag = bool(args.get("apply", True))
        src_track = int(args.get("source_audio_track", 1))
        dst_track = int(args.get("target_audio_track", 2))
        preset = str(args.get("preset", "studio_5k_mic"))
        auto_master = bool(args.get("auto_master", True))

        extracted = self.client.post(
            "/api/voice/extract-source",
            {
                "source_mode": "resolve_timeline",
                "source_audio_track": src_track,
            },
            timeout_sec=120.0,
        )
        job_id = str(extracted["job_id"])
        raw_wav_path = str(extracted["raw_wav_path"])

        if not apply_flag:
            profiled = self.client.post(
                "/api/voice/auto-profile",
                {"raw_wav_path": raw_wav_path, "base_preset": preset},
                timeout_sec=60.0,
            )
            return {
                "job_id": job_id,
                "filename": extracted.get("filename"),
                "metrics": extracted.get("metrics"),
                "profile": profiled.get("profile"),
                "recommended_settings": profiled.get("recommended_settings"),
                "applied_fixes": profiled.get("applied_fixes"),
                "applied": False,
            }

        processed = self.client.post(
            "/api/voice/process",
            {
                "job_id": job_id,
                "raw_wav_path": raw_wav_path,
                "settings": {"preset": preset},
                "auto_master": auto_master,
                "timeline_fps": float(args.get("timeline_fps", 24.0)),
                "source_audio_track": src_track,
                "track_index": dst_track,
                "mute_original_track": bool(args.get("mute_original_track", True)),
                "replace_existing": True,
                "dispatch_to_resolve": True,
            },
            timeout_sec=180.0,
        )
        return {
            "job_id": job_id,
            "output_wav_path": processed.get("output_wav_path"),
            "before_metrics": processed.get("before_metrics"),
            "after_metrics": processed.get("after_metrics"),
            "auto_profile": processed.get("auto_profile"),
            "applied_fixes": processed.get("applied_fixes"),
            "dispatched": processed.get("dispatched"),
            "bridge_result": processed.get("bridge_result"),
        }

    def _tool_generate_motion_broll(self, args: dict[str, Any]) -> dict[str, Any]:
        words = args.get("words") or []
        script_text = str(args.get("script_text") or "").strip() or None
        source_mode = "words" if words else ("script" if script_text else "resolve_timeline")
        payload: dict[str, Any] = {
            "style": str(args.get("style", "eclipse")),
            "density": str(args.get("density", "balanced")),
            "theme": str(args.get("theme", "auto")),
            "aspect_ratio": str(args.get("aspect_ratio", "9:16")),
            "source_mode": source_mode,
            "audio_track_index": int(args.get("audio_track_index", 1)),
            "words": words,
            "script_text": script_text,
            "apply_to_resolve": bool(args.get("apply", True)),
            "video_track_index": int(args.get("track_index", 2)),
            "add_markers": bool(args.get("add_markers", True)),
            "replace_existing": bool(args.get("replace_existing", False)),
        }
        res = self.client.post("/api/motion/render-and-apply", payload, timeout_sec=300.0)
        return {
            "job_id": res.get("job_id"),
            "style": res.get("style"),
            "renderer_used": res.get("renderer_used"),
            "output_dir": res.get("output_dir"),
            "clip_count": len(res.get("clips") or []),
            "clips": [
                {
                    "id": c.get("id"),
                    "start_sec": c.get("start_sec"),
                    "end_sec": c.get("end_sec"),
                    "file_path": c.get("file_path"),
                    "keyframe_at_zero": c.get("keyframe_at_zero"),
                }
                for c in (res.get("clips") or [])
            ],
            "dispatched": res.get("dispatched"),
            "bridge_result": res.get("bridge_result"),
            "warnings": res.get("warnings") or [],
        }

    def _tool_clean_project(self, args: dict[str, Any]) -> dict[str, Any]:
        if not bool(args.get("confirm", False)):
            return self.client.get("/api/cleanup/preview", timeout_sec=30.0)
        payload = {
            "confirm": True,
            "clean_resolve_project": bool(args.get("clean_resolve_project", True)),
            "clean_project_cache": bool(args.get("clean_project_cache", True)),
            "clean_all_resolve_cache": bool(args.get("clean_all_resolve_cache", False)),
            "clean_project_media": bool(args.get("clean_project_media", True)),
            "clean_shared_media": bool(args.get("clean_shared_media", False)),
            "clean_temp_files": bool(args.get("clean_temp_files", True)),
        }
        return self.client.post("/api/cleanup/execute", payload, timeout_sec=90.0)

    def _tool_api_request(self, args: dict[str, Any]) -> dict[str, Any]:
        method = str(args.get("method") or "GET").upper()
        path = str(args.get("path") or "").strip()
        if method not in {"GET", "POST"}:
            raise SilenceCutAPIError(f"Unsupported HTTP method: {method}. Only GET and POST are allowed.")
        if not path.startswith("/api/"):
            raise SilenceCutAPIError("path must start with '/api/' for safety.")
        if method == "GET":
            res = self.client.get(path)
        else:
            res = self.client.post(path, args.get("body") or {})
        return res if isinstance(res, dict) else {"result": res}

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 protocol handling
    # ------------------------------------------------------------------

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single decoded JSON-RPC 2.0 message and return a response dict (or None for notifications)."""
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        # JSON-RPC notifications have no "id" and must not produce a response.
        if req_id is None and isinstance(method, str) and method.startswith("notifications/"):
            return None

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or SUPPORTED_PROTOCOL_VERSIONS[0])
            negotiated = (
                client_proto
                if client_proto in SUPPORTED_PROTOCOL_VERSIONS
                else SUPPORTED_PROTOCOL_VERSIONS[0]
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(tool_name, str) or tool_name not in self._handlers:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32602,
                        "message": f"Unknown tool: {tool_name}",
                    },
                }
            if not isinstance(arguments, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32602,
                        "message": "Tool arguments must be a JSON object.",
                    },
                }
            try:
                data = self._handlers[tool_name](arguments)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, indent=2)}],
                        "isError": False,
                    },
                }
            except SilenceCutAPIError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Unexpected SilenceCut MCP error: {exc}"}],
                        "isError": True,
                    },
                }

        if req_id is None:
            return None

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        """Read newline-delimited JSON-RPC 2.0 requests from stdin and write responses to stdout."""
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout

        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
                if not isinstance(msg, dict):
                    raise ValueError("JSON-RPC payload must be an object.")
            except Exception as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                out_stream.write(json.dumps(err_resp) + "\n")
                out_stream.flush()
                continue

            response = self.handle_message(msg)
            if response is not None:
                out_stream.write(json.dumps(response) + "\n")
                out_stream.flush()


def main() -> None:
    server = SilenceCutMCPServer()
    server.serve_stdio()


if __name__ == "__main__":
    main()
