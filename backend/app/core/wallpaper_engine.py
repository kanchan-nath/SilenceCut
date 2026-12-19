"""Core logic for Background Wallpaper (V1 Auto-Loop + Smart Track Shift).

Handles:
- Permanent settings persistence in ~/.silencecut/wallpaper_settings.json
- Media Pool clip matching (exact -> case-insensitive exact -> substring)
- Exact mixed-FPS tiling frame plan calculation (zero quality loss via Resolve AppendToTimeline)
- Smart +1 track shift planning with re-run safety (never double-shifts if V1 already holds wallpaper)
- Safe preview path registration & validation for disk-backed clips and cached Compound Clip previews
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.core.wallpaper_schemas import (
    WallpaperClipInfo,
    WallpaperSettings,
    WallpaperShiftPlan,
    WallpaperTrackMove,
    WallpaperTrackSummary,
)

DEFAULT_SETTINGS_PATH = Path.home() / ".silencecut" / "wallpaper_settings.json"
MAX_RECENT_CLIPS = 12
ALLOWED_PREVIEW_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}


def get_wallpaper_settings_path() -> Path:
    env_override = os.environ.get("SILENCECUT_WALLPAPER_SETTINGS_PATH", "").strip()
    if env_override:
        return Path(env_override).expanduser()
    return DEFAULT_SETTINGS_PATH


def load_wallpaper_settings() -> WallpaperSettings:
    """Load persisted wallpaper settings from disk (returns clean defaults if missing)."""
    path = get_wallpaper_settings_path()
    if not path.is_file():
        return WallpaperSettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return WallpaperSettings()
        return WallpaperSettings.model_validate(raw)
    except Exception:
        return WallpaperSettings()


def save_wallpaper_settings(settings: WallpaperSettings) -> WallpaperSettings:
    """Atomically persist wallpaper settings to ~/.silencecut/wallpaper_settings.json."""
    deduped_recent: list[str] = []
    seen: set[str] = set()
    for name in settings.recent_clip_names:
        cleaned = name.strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            deduped_recent.append(cleaned)
    if settings.default_clip_name.strip():
        d_clean = settings.default_clip_name.strip()
        if d_clean.lower() not in seen:
            deduped_recent.insert(0, d_clean)

    normalized = WallpaperSettings(
        default_clip_name=settings.default_clip_name.strip(),
        lock_v1=bool(settings.lock_v1),
        smart_shift=bool(settings.smart_shift),
        recent_clip_names=deduped_recent[:MAX_RECENT_CLIPS],
    )

    path = get_wallpaper_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(normalized.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp_path, path)
    return normalized


def match_wallpaper_clip(
    clips: list[WallpaperClipInfo],
    query_name: str,
) -> WallpaperClipInfo | None:
    """Find the best matching Media Pool clip by name.

    Precedence:
    1. Exact case-sensitive name match
    2. Exact case-insensitive name match
    3. Case-insensitive substring match (preferring shorter/closer names)
    """
    q = (query_name or "").strip()
    if not q or not clips:
        return None

    for clip in clips:
        if clip.name == q:
            return clip

    q_lower = q.lower()
    for clip in clips:
        if clip.name.lower() == q_lower:
            return clip

    substring_matches = [clip for clip in clips if q_lower in clip.name.lower()]
    if substring_matches:
        substring_matches.sort(key=lambda c: (len(c.name), c.name.lower()))
        return substring_matches[0]

    return None


def filter_media_pool_clips(
    clips: list[WallpaperClipInfo],
    query: str,
) -> list[WallpaperClipInfo]:
    """Filter Media Pool clips by substring across clip name and bin path."""
    q = (query or "").strip().lower()
    if not q:
        return list(clips)
    return [
        clip
        for clip in clips
        if q in clip.name.lower() or q in clip.bin_path.lower()
    ]


def compute_wallpaper_tile_plan(
    *,
    timeline_start_frame: int,
    timeline_duration_sec: float,
    timeline_fps: float,
    clip_duration_sec: float,
    clip_fps: float,
) -> list[dict[str, int]]:
    """Compute exact native-FPS source ranges and timeline-FPS recordFrame placements.

    Resolve's MediaPool:AppendToTimeline expects:
    - startFrame / endFrame (inclusive) in the CLIP's native FPS
    - recordFrame in the TIMELINE's FPS (offset from timeline_start_frame)
    """
    if clip_duration_sec <= 0:
        raise ValueError("Wallpaper clip duration must be greater than 0 seconds.")
    if timeline_fps <= 0 or clip_fps <= 0:
        raise ValueError("Timeline FPS and clip FPS must be greater than 0.")
    if timeline_duration_sec <= 0:
        return []

    total_tl_frames = int(round(timeline_duration_sec * timeline_fps))
    if total_tl_frames <= 0:
        return []

    full_clip_tl_frames = max(1, int(round(clip_duration_sec * timeline_fps)))
    full_clip_src_frames = max(1, int(round(clip_duration_sec * clip_fps)))

    tiles: list[dict[str, int]] = []
    placed_tl_frames = 0
    max_tiles = 2000  # safety guard against absurdly tiny clips

    while placed_tl_frames < total_tl_frames and len(tiles) < max_tiles:
        remaining_tl_frames = total_tl_frames - placed_tl_frames
        if remaining_tl_frames >= full_clip_tl_frames:
            tile_tl_frames = full_clip_tl_frames
            src_end_frame = full_clip_src_frames - 1
        else:
            tile_tl_frames = remaining_tl_frames
            ratio = remaining_tl_frames / float(timeline_fps)
            src_frames = max(1, min(full_clip_src_frames, int(round(ratio * clip_fps))))
            src_end_frame = src_frames - 1

        tiles.append(
            {
                "startFrame": 0,
                "endFrame": max(0, src_end_frame),
                "recordFrame": int(timeline_start_frame + placed_tl_frames),
            }
        )
        placed_tl_frames += tile_tl_frames

    return tiles


def compute_shift_plan(
    tracks: list[WallpaperTrackSummary],
    *,
    target_clip_name: str,
    smart_shift: bool = True,
) -> WallpaperShiftPlan:
    """Determine whether existing video tracks should shift +1 before placing V1 wallpaper.

    Re-run safety: if V1 already consists solely of clips matching `target_clip_name`,
    do NOT shift again — replace/re-tile V1 in place instead.
    """
    by_idx = {t.track_index: t for t in tracks}
    v1 = by_idx.get(1)
    target_lower = (target_clip_name or "").strip().lower()

    v1_has_clips = bool(v1 and v1.clip_count > 0)
    v1_is_wallpaper = False
    if v1_has_clips and target_lower and v1 is not None and v1.clip_names:
        v1_is_wallpaper = all(
            (name or "").strip().lower() == target_lower
            or target_lower in (name or "").strip().lower()
            for name in v1.clip_names
        )

    if v1_is_wallpaper:
        return WallpaperShiftPlan(
            should_shift=False,
            v1_already_has_wallpaper=True,
            replace_existing_v1=True,
            moves=[],
            summary="V1 already contains this wallpaper — will re-tile V1 cleanly without shifting other tracks.",
        )

    if not v1_has_clips:
        return WallpaperShiftPlan(
            should_shift=False,
            v1_already_has_wallpaper=False,
            replace_existing_v1=False,
            moves=[],
            summary="Track V1 is empty — wallpaper will be tiled directly onto V1.",
        )

    if not smart_shift:
        return WallpaperShiftPlan(
            should_shift=False,
            v1_already_has_wallpaper=False,
            replace_existing_v1=False,
            moves=[],
            summary="Smart Shift is off — wallpaper will be placed on V1 without moving existing tracks.",
        )

    populated = sorted(
        [t for t in tracks if t.clip_count > 0],
        key=lambda t: t.track_index,
        reverse=True,
    )
    moves = [
        WallpaperTrackMove(
            from_track=t.track_index,
            to_track=t.track_index + 1,
            clip_count=t.clip_count,
        )
        for t in populated
    ]
    move_desc = ", ".join(f"V{m.from_track}→V{m.to_track}" for m in reversed(moves))
    return WallpaperShiftPlan(
        should_shift=True,
        v1_already_has_wallpaper=False,
        replace_existing_v1=False,
        moves=moves,
        summary=f"Will shift existing video tracks up ({move_desc}) preserving all properties & audio, then tile wallpaper on V1.",
    )


def build_preview_url(file_path: str) -> str | None:
    """Return a local backend streaming URL for an existing readable video file."""
    cleaned = (file_path or "").strip()
    if not cleaned:
        return None
    p = Path(cleaned).expanduser()
    if p.suffix.lower() not in ALLOWED_PREVIEW_EXTENSIONS:
        return None
    if not p.is_file():
        return None
    return f"/api/wallpaper-bg/preview-media?path={quote(str(p), safe='')}"


def make_compound_preview_filename(clip_name: str, clip_media_id: str = "") -> str:
    """Stable filename slug for caching a Resolve Compound Clip preview MP4."""
    key = f"{clip_name.strip()}::{clip_media_id.strip()}".encode("utf-8")
    digest = hashlib.sha1(key).hexdigest()[:12]
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in clip_name.strip())[:36].strip("_")
    return f"wallpaper_preview_{safe or 'clip'}_{digest}"


def normalize_clip_from_bridge(raw: dict[str, Any], cached_preview_dir: Path | None = None) -> WallpaperClipInfo:
    """Convert a Lua bridge clip table into a validated WallpaperClipInfo with preview_url if available."""
    name = str(raw.get("name") or "").strip()
    media_id = str(raw.get("media_id") or "").strip()
    file_path = str(raw.get("file_path") or "").strip()
    is_compound = bool(raw.get("is_compound", False)) or (not file_path)

    preview_url = build_preview_url(file_path) if file_path else None
    if not preview_url and is_compound and cached_preview_dir is not None and name:
        stem = make_compound_preview_filename(name, media_id)
        for ext in (".mp4", ".mov"):
            cand = cached_preview_dir / f"{stem}{ext}"
            if cand.is_file():
                preview_url = build_preview_url(str(cand))
                break

    dur = float(raw.get("duration_sec") or 0.0)
    fps = float(raw.get("fps") or 24.0)
    if not math.isfinite(dur) or dur < 0:
        dur = 0.0
    if not math.isfinite(fps) or fps <= 0:
        fps = 24.0

    return WallpaperClipInfo(
        media_id=media_id,
        name=name or "Unnamed Clip",
        bin_path=str(raw.get("bin_path") or "Master"),
        file_path=file_path,
        duration_sec=round(dur, 3),
        fps=round(fps, 3),
        width=max(0, int(raw.get("width") or 0)),
        height=max(0, int(raw.get("height") or 0)),
        is_compound=is_compound,
        preview_url=preview_url,
    )
