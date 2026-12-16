"""Pydantic schemas for Tab 18: Image Animation + Auto-Synced SFX."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ImageAnimPresetId = Literal[
    "pop_up",
    "slide_up_pop",
    "ball_drop",
    "slam_impact",
    "elastic_whip",
    "icon_tilt_pop",
    "cash_ping",
    "zoom_out_settle",
    "tech_glitch",
]

ImageAnimDirection = Literal["bottom", "top", "left", "right"]
ImageAnimExit = Literal["none", "pop_out", "slide_down"]


class ImageAnimPresetInfo(BaseModel):
    """Metadata for a built-in YouTuber-style image animation preset."""

    id: ImageAnimPresetId
    name: str
    short_desc: str
    best_for: str
    default_duration_sec: float
    supports_direction: bool = False
    default_direction: ImageAnimDirection = "bottom"
    default_motion_blur: bool = True
    recommended_sfx_categories: list[str] = Field(default_factory=list)
    preferred_sfx_keywords: list[str] = Field(default_factory=list)
    badge: str = ""


class ImageAnimParams(BaseModel):
    """User-configurable animation and SFX sync parameters."""

    preset_id: ImageAnimPresetId = "pop_up"
    duration_sec: float = Field(default=0.26, ge=0.12, le=1.2)
    direction: ImageAnimDirection = "bottom"
    motion_blur: bool = True
    exit_animation: ImageAnimExit = "none"
    exit_duration_sec: float = Field(default=0.22, ge=0.10, le=0.80)
    sfx_enabled: bool = True
    sfx_asset_id: str | None = None
    sfx_gain_offset_db: float = Field(default=0.0, ge=-18.0, le=12.0)
    audio_track_index: int = Field(default=3, ge=1, le=16)


class ImageAnimEditTransform(BaseModel):
    """Edit-page Inspector Transform & Crop snapshot for a Resolve timeline clip."""

    zoom_x: float = 1.0
    zoom_y: float = 1.0
    pan: float = 0.0
    tilt: float = 0.0
    crop_left: float = 0.0
    crop_right: float = 0.0
    crop_top: float = 0.0
    crop_bottom: float = 0.0


class ImageAnimClipInfo(BaseModel):
    """Summary of a candidate image/overlay clip on the DaVinci Resolve timeline."""

    track_index: int
    clip_index: int
    name: str
    file_path: str = ""
    tl_start: float
    tl_end: float
    tl_start_frame: int = 0
    tl_end_frame: int = 0
    duration_sec: float
    duration_frames: int = 0
    is_under_playhead: bool = False
    has_fusion_comp: bool = False
    has_delta_keyer: bool = False
    has_image_anim: bool = False
    applied_preset_id: str | None = None
    applied_sfx_tag: str | None = None
    applied_sfx_track: int | None = None
    edit_transform: ImageAnimEditTransform = Field(default_factory=ImageAnimEditTransform)


class ImageAnimContextResponse(BaseModel):
    """Live DaVinci Resolve timeline context for Image Animation."""

    connected: bool
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    timeline_start_frame: int = 0
    timeline_width: int = 1920
    timeline_height: int = 1080
    video_track_count: int = 1
    audio_track_count: int = 1
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    playhead_sec: float = 0.0
    playhead_frame: int = 0
    active_clip: ImageAnimClipInfo | None = None
    clips: list[ImageAnimClipInfo] = Field(default_factory=list)
    undo_available: bool = False


class ImageAnimSfxOption(BaseModel):
    """SFX asset summary for UI selection and Web Audio preview."""

    id: str
    name: str
    category: str
    duration_ms: int
    sync_mode: str
    peak_offset_ms: int
    preview_url: str


class ImageAnimSfxCatalogResponse(BaseModel):
    """Catalog of indexed local SFX assets plus per-preset auto-matched defaults."""

    total: int
    assets: list[ImageAnimSfxOption] = Field(default_factory=list)
    recommended_by_preset: dict[str, str] = Field(default_factory=dict)


class ImageAnimPreviewFrameRequest(BaseModel):
    """Request to export/extract a still frame of the selected clip for live animation preview."""

    track_index: int = Field(ge=1, le=16)
    clip_index: int = Field(ge=0)
    sample_time_sec: float | None = None
    job_id: str | None = None


class ImageAnimPreviewFrameResponse(BaseModel):
    """Response containing a preview URL for the selected clip."""

    job_id: str
    clip_name: str
    preview_url: str
    timeline_width: int = 1920
    timeline_height: int = 1080


class ImageAnimApplyRequest(BaseModel):
    """Request to apply an image animation + synced SFX to a specific Resolve clip."""

    track_index: int = Field(ge=1, le=16)
    clip_index: int = Field(ge=0)
    params: ImageAnimParams = Field(default_factory=ImageAnimParams)


class ImageAnimApplyResponse(BaseModel):
    """Result of applying native Fusion animation + synced SFX."""

    track_index: int
    clip_index: int
    clip_name: str
    preset_id: ImageAnimPresetId
    sfx_applied: bool = False
    sfx_asset_name: str | None = None
    sfx_start_sec: float | None = None
    sfx_duration_ms: int | None = None
    sfx_tag: str | None = None
    audio_track_index: int | None = None
    undo_available: bool = False
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str


class ImageAnimRemoveRequest(BaseModel):
    """Request to strip SilenceCut Image Animation + its linked SFX from a clip."""

    track_index: int = Field(ge=1, le=16)
    clip_index: int = Field(ge=0)
    audio_track_index: int | None = Field(default=None, ge=1, le=16)


class ImageAnimRemoveResponse(BaseModel):
    """Result of removing an image animation and its linked SFX clip."""

    track_index: int
    clip_index: int
    removed_nodes: int = 0
    removed_sfx_clips: int = 0
    restored_crop: bool = False
    undo_available: bool = False
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str


class ImageAnimUndoRequest(BaseModel):
    """Request to undo the last Image Animation action on a specific clip."""

    track_index: int = Field(ge=1, le=16)
    clip_index: int = Field(ge=0)


class ImageAnimUndoResponse(BaseModel):
    """Result of undoing the last Image Animation action on a clip."""

    track_index: int
    clip_index: int
    restored_mode: Literal["original", "previous_animation"]
    restored_preset_id: str | None = None
    undo_remaining: int = 0
    message: str


class ImageAnimBatchApplyRequest(BaseModel):
    """Apply a rotating sequence of animation presets + auto-synced SFX to clips on a video track."""

    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None

    track_index: int = Field(ge=1, le=16)
    preset_ids: list[ImageAnimPresetId] = Field(min_length=1, max_length=9)
    direction: ImageAnimDirection = "bottom"
    motion_blur: bool = True
    exit_animation: ImageAnimExit = "none"
    exit_duration_sec: float = Field(default=0.22, ge=0.10, le=0.80)
    sfx_enabled: bool = True
    sfx_gain_offset_db: float = Field(default=0.0, ge=-18.0, le=12.0)
    audio_track_index: int = Field(default=3, ge=1, le=16)


class ImageAnimBatchClipResult(BaseModel):
    """Per-clip result inside a Batch Track Apply operation."""

    clip_index: int
    clip_name: str
    preset_id: ImageAnimPresetId
    sfx_applied: bool = False
    sfx_asset_name: str | None = None


class ImageAnimBatchApplyResponse(BaseModel):
    """Summary of applying rotating animations + SFX across an entire video track."""

    track_index: int
    total_clips: int
    applied_count: int
    sfx_applied_count: int = 0
    preset_cycle: list[ImageAnimPresetId] = Field(default_factory=list)
    results: list[ImageAnimBatchClipResult] = Field(default_factory=list)
    message: str


class ImageAnimBatchRemoveRequest(BaseModel):
    """Remove SilenceCut Image Animation + linked SFX from clips on a video track."""

    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None

    track_index: int = Field(ge=1, le=16)
    audio_track_index: int | None = Field(default=None, ge=1, le=16)


class ImageAnimBatchRemoveResponse(BaseModel):
    """Summary of removing animations and linked SFX across a video track."""

    track_index: int
    total_clips: int
    removed_clips: int = 0
    removed_nodes: int = 0
    removed_sfx_clips: int = 0
    message: str
