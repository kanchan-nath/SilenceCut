"""Pydantic schemas for Background Wallpaper (V1 Auto-Loop + Smart Track Shift)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class WallpaperSettings(BaseModel):
    """Persisted user defaults for Background Wallpaper placement."""

    default_clip_name: str = ""
    lock_v1: bool = True
    smart_shift: bool = True
    recent_clip_names: list[str] = Field(default_factory=list)


class WallpaperSettingsUpdate(BaseModel):
    """Partial or full update payload for Wallpaper settings."""

    default_clip_name: str | None = None
    lock_v1: bool | None = None
    smart_shift: bool | None = None
    recent_clip_names: list[str] | None = None


class WallpaperClipInfo(BaseModel):
    """Metadata for a Media Pool clip or Compound Clip eligible as a V1 wallpaper."""

    media_id: str = ""
    name: str
    bin_path: str = "Master"
    file_path: str = ""
    duration_sec: float = 0.0
    fps: float = 24.0
    width: int = 0
    height: int = 0
    is_compound: bool = False
    preview_url: str | None = None


class WallpaperTrackSummary(BaseModel):
    """Current clip occupancy and lock state of a Resolve video track."""

    track_index: int = Field(ge=1)
    clip_count: int = 0
    clip_names: list[str] = Field(default_factory=list)
    is_locked: bool = False


class WallpaperTrackMove(BaseModel):
    """Planned +1 track shift for an existing video track."""

    from_track: int = Field(ge=1)
    to_track: int = Field(ge=2)
    clip_count: int = 0


class WallpaperShiftPlan(BaseModel):
    """Preview of how existing video tracks will move before placing V1 wallpaper."""

    should_shift: bool = False
    v1_already_has_wallpaper: bool = False
    replace_existing_v1: bool = False
    moves: list[WallpaperTrackMove] = Field(default_factory=list)
    summary: str = ""


class WallpaperContextResponse(BaseModel):
    """Live Resolve Media Pool + timeline track occupancy context."""

    connected: bool
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    timeline_start_frame: int = 0
    timeline_end_frame: int = 0
    timeline_duration_sec: float = 0.0
    video_track_count: int = 1
    tracks: list[WallpaperTrackSummary] = Field(default_factory=list)
    clips: list[WallpaperClipInfo] = Field(default_factory=list)
    settings: WallpaperSettings = Field(default_factory=WallpaperSettings)
    matched_clip: WallpaperClipInfo | None = None
    shift_plan: WallpaperShiftPlan = Field(default_factory=WallpaperShiftPlan)


class WallpaperImportLocalRequest(BaseModel):
    """Import a local video file from macOS into Resolve Media Pool."""

    file_path: str
    bin_name: str = "SilenceCut Wallpaper"
    set_as_default: bool = True


class WallpaperImportLocalResponse(BaseModel):
    clip: WallpaperClipInfo | None = None
    message: str = ""
    bridge_result: dict[str, Any] = Field(default_factory=dict)


class WallpaperRenderPreviewRequest(BaseModel):
    """Render a lightweight cached preview MP4 for a Resolve Compound Clip."""

    clip_name: str
    clip_media_id: str = ""
    max_duration_sec: float = Field(default=20.0, ge=1.0, le=60.0)


class WallpaperRenderPreviewResponse(BaseModel):
    clip_name: str
    preview_url: str
    preview_path: str
    duration_sec: float = 0.0
    cached: bool = False
    message: str = ""


class WallpaperApplyRequest(BaseModel):
    """Apply looping V1 Background Wallpaper with optional Smart Track Shift & V1 Lock."""

    clip_name: str = ""
    clip_media_id: str = ""
    smart_shift: bool = True
    lock_v1: bool = True
    save_as_default: bool = False
    replace_existing_v1: bool | None = None


class WallpaperApplyResponse(BaseModel):
    clip_name: str
    tiles_placed: int = 0
    shifted_tracks: bool = False
    shifted_clips: int = 0
    replaced_existing_v1: bool = False
    v1_locked: bool = True
    timeline_duration_sec: float = 0.0
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str = ""


class WallpaperRemoveRequest(BaseModel):
    """Remove V1 wallpaper clips and optionally un-shift tracks back down."""

    unshift_tracks: bool = True
    unlock_v1: bool = True
    clip_name: str = ""


class WallpaperRemoveResponse(BaseModel):
    removed_clips: int = 0
    unshifted_tracks: bool = False
    v1_unlocked: bool = True
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str = ""
