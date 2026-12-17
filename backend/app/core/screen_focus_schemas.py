"""Pydantic schemas for the SilenceCut Screen Zoom & Pan Focus Animator (Tab 20)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

EmphasisMode = Literal["zoom_only", "spotlight_dim", "highlight_box"]
FocusBoxShape = Literal["rect", "square", "circle"]
TimingMode = Literal["auto_paced", "timestamp_pinned"]
ScreenFocusSourceMode = Literal["timeline_clip", "attached_image"]
SfxPresetId = Literal["soft_whoosh", "crisp_ui_whoosh", "cinematic_glide", "subtle_click_glide", "none"]
EasingStyle = Literal["ease_in_out", "cinematic", "snappy"]


class FocusWaypoint(BaseModel):
    """A single focus point on the macOS screen in normalized UI coordinates (0..1, top-left origin)."""

    x: float = Field(default=0.30, ge=0.02, le=0.98)
    y: float = Field(default=0.35, ge=0.02, le=0.98)
    zoom: float = Field(default=2.2, ge=1.0, le=5.0)
    hold_sec: float = Field(default=0.35, ge=0.0, le=10.0)
    # Optional exact timestamp (seconds from marked segment start) used in timestamp_pinned mode
    time_sec: float | None = Field(default=None, ge=0.0, le=3600.0)
    # Optional per-waypoint visual emphasis & focus shape overrides (None = inherit global)
    box_width: float | None = Field(default=None, ge=0.05, le=0.95)
    box_height: float | None = Field(default=None, ge=0.05, le=0.95)
    box_shape: FocusBoxShape | None = None
    box_corner_radius: float | None = Field(default=None, ge=0.0, le=1.0)
    emphasis_mode: EmphasisMode | None = None


class ScreenFocusParams(BaseModel):
    """Full user configuration for Screen Zoom & Pan Focus animation."""

    preset_id: str = "gmail_left_to_right"
    timing_mode: TimingMode = "auto_paced"
    waypoints: list[FocusWaypoint] = Field(
        default_factory=lambda: [
            FocusWaypoint(x=0.28, y=0.35, zoom=2.2, hold_sec=0.35),
            FocusWaypoint(x=0.72, y=0.35, zoom=2.2, hold_sec=0.35),
        ],
        min_length=1,
        max_length=8,
    )
    zoom_in_sec: float = Field(default=0.50, ge=0.1, le=3.0)
    pan_sec: float = Field(default=1.40, ge=0.1, le=12.0)
    zoom_out_sec: float = Field(default=0.50, ge=0.1, le=3.0)
    easing: EasingStyle = "ease_in_out"

    # Visual emphasis mode (user-selectable)
    emphasis_mode: EmphasisMode = "spotlight_dim"
    dim_opacity: float = Field(default=0.62, ge=0.1, le=0.92)
    focus_box_width: float = Field(default=0.34, ge=0.06, le=0.95)
    focus_box_height: float = Field(default=0.20, ge=0.05, le=0.95)
    focus_box_corner_radius: float = Field(default=0.08, ge=0.0, le=1.0)
    highlight_color: str = "#F59E0B"
    highlight_border_px: float = Field(default=5.0, ge=1.0, le=20.0)
    highlight_opacity: float = Field(default=0.95, ge=0.1, le=1.0)

    # Synced smooth SFX
    sfx_preset: SfxPresetId = "soft_whoosh"
    sfx_volume_db: float = Field(default=-6.0, ge=-30.0, le=6.0)
    sfx_muted: bool = False


class ScreenFocusPresetInfo(BaseModel):
    id: str
    name: str
    tagline: str
    description: str
    params: ScreenFocusParams


class ScreenFocusSfxPresetInfo(BaseModel):
    id: SfxPresetId
    name: str
    tagline: str
    preview_url: str | None = None


class ScreenFocusPresetsResponse(BaseModel):
    focus_presets: list[ScreenFocusPresetInfo]
    sfx_presets: list[ScreenFocusSfxPresetInfo]


class ScreenFocusClipInfo(BaseModel):
    clip_index: int
    name: str
    file_path: str = ""
    tl_start: float
    tl_end: float
    source_start_sec: float = 0.0
    source_width: int | None = None
    source_height: int | None = None
    duration_sec: float
    in_marked_range: bool = True
    has_screen_focus: bool = False


class ScreenFocusContextResponse(BaseModel):
    connected: bool
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    timeline_width: int = 1920
    timeline_height: int = 1080
    track_index: int = 2
    audio_track_index: int = 3
    video_track_count: int = 3
    audio_track_count: int = 4
    playhead_sec: float = 0.0
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    clips: list[ScreenFocusClipInfo] = Field(default_factory=list)


class ScreenFocusUploadResponse(BaseModel):
    file_name: str
    file_path: str
    preview_url: str
    width: int | None = None
    height: int | None = None


class ScreenFocusPreviewRequest(BaseModel):
    track_index: int = Field(default=2, ge=1, le=16)
    clip_index: int | None = None
    use_mark_in_out: bool = True


class ScreenFocusPreviewResponse(BaseModel):
    job_id: str
    timeline_width: int
    timeline_height: int
    sample_time_sec: float
    clip_name: str
    preview_url: str


class ScreenFocusVideoPreviewRequest(BaseModel):
    track_index: int = Field(default=2, ge=1, le=16)
    clip_index: int | None = None
    use_mark_in_out: bool = True


class ScreenFocusVideoPreviewResponse(BaseModel):
    job_id: str
    timeline_width: int
    timeline_height: int
    fps: float
    duration_sec: float
    segment_start_sec: float
    segment_end_sec: float
    clip_name: str
    video_url: str


class ScreenFocusApplyRequest(BaseModel):
    source_mode: ScreenFocusSourceMode = "timeline_clip"
    attached_image_path: str | None = None
    track_index: int = Field(default=2, ge=1, le=16)
    audio_track_index: int = Field(default=3, ge=1, le=16)
    clip_indices: list[int] = Field(default_factory=list)
    use_mark_in_out: bool = True
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    duration_sec: float = Field(default=3.5, ge=0.5, le=60.0)
    timeline_fps: float = Field(default=24.0, ge=12.0, le=120.0)
    timeline_width: int = Field(default=1920, ge=320, le=7680)
    timeline_height: int = Field(default=1080, ge=240, le=4320)
    params: ScreenFocusParams = Field(default_factory=ScreenFocusParams)


class ScreenFocusApplyResponse(BaseModel):
    track_index: int
    audio_track_index: int
    applied_clips: int
    sfx_clips_added: int = 0
    project_saved: bool | None = None
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str


class ScreenFocusRemoveRequest(BaseModel):
    track_index: int = Field(default=2, ge=1, le=16)
    audio_track_index: int = Field(default=3, ge=1, le=16)
    clip_indices: list[int] = Field(default_factory=list)
    use_mark_in_out: bool = True
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    remove_attached_image: bool = False


class ScreenFocusRemoveResponse(BaseModel):
    track_index: int
    removed_clips: int
    removed_sfx_clips: int = 0
    project_saved: bool | None = None
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str
