"""Pydantic schemas for Tab 9 (Video Transitions — Tech & Documentary Hybrid Engine)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

TransitionTier = Literal["native", "overlay"]

TransitionPresetId = Literal[
    # Tier A: Native DaVinci Resolve 21.2 AddTransition (zero disk, real-time GPU)
    "cross_dissolve",
    "dip_to_black",
    "blur_dissolve",
    "smooth_cut",
    "push_left",
    "slide_left",
    "edge_wipe",
    # Tier B: Lightweight Cached ProRes 4444 Alpha + Synced SFX Overlays (0 handles needed)
    "bright_flash",
    "whip_pan_left",
    "whip_pan_right",
    "film_burn",
    "paper_rip",
    "rgb_glitch",
    "shutter_flash",
    "ink_wipe",
]

TransitionSfxId = Literal[
    "auto",
    "flash_lens_flare",
    "flash_swoosh",
    "flash_wind",
    "flash_synth",
    "whoosh",
    "paper_rip",
    "glitch",
    "shutter",
    "none",
]
TransitionAutoMode = Literal["all_spaced", "every_2nd", "every_3rd", "broll_edges"]
TransitionResolution = Literal["720p", "1080p"]
FlashDirection = Literal[
    "bottom_to_top",
    "top_to_bottom",
    "full_bloom",
    "left_to_right",
    "right_to_left",
]
CutDetectionMode = Literal["adjacent_cuts", "clip_starts", "clip_ends", "clip_both"]
CutEdgeKind = Literal["cut", "clip_start", "clip_end"]


class TransitionPresetInfo(BaseModel):
    """Metadata for a built-in native or lightweight overlay video transition."""

    id: TransitionPresetId
    label: str
    tier: TransitionTier
    category: str
    creator_style: str
    description: str
    default_duration_frames: int
    default_duration_sec: float
    resolve_type: str | None = None
    resolve_category: str | None = None
    paired_sfx: TransitionSfxId = "whoosh"
    accent_hex: str = "#F59E0B"


class TimelineCutPoint(BaseModel):
    """A cut point (edit seam or track clip entry/exit) on a Resolve video track."""

    cut_index: int
    time_sec: float
    frame_offset: int
    left_clip_index: int
    right_clip_index: int
    left_clip_name: str
    right_clip_name: str
    has_handles: bool = True
    track_index: int = 1
    edge_kind: CutEdgeKind = "cut"


class TransitionsCutsResponse(BaseModel):
    """Detected cut or clip-trigger points on a Resolve video track."""

    connected: bool
    timeline_name: str = ""
    timeline_fps: float = 24.0
    track_index: int = 1
    video_track_count: int = 1
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    scoped_to_mark_in_out: bool = False
    detection_mode: CutDetectionMode = "adjacent_cuts"
    clip_count: int = 0
    cuts: list[TimelineCutPoint] = Field(default_factory=list)


class TransitionAutoPickRequest(BaseModel):
    """Smart cut selector with minimum spacing guard to avoid over-editing."""

    cuts: list[TimelineCutPoint]
    mode: TransitionAutoMode = "all_spaced"
    min_spacing_sec: float = Field(default=4.0, ge=0.5, le=60.0)
    max_count: int = Field(default=25, ge=1, le=200)


class TransitionAutoPickResponse(BaseModel):
    """Selected cut indices after applying smart pacing rules."""

    selected_cut_indices: list[int]
    total_cuts: int
    selected_count: int
    min_spacing_sec: float


class OverlayTransitionSettings(BaseModel):
    """Lightweight render settings for Tier B ProRes 4444 Alpha overlay transitions."""

    preset_id: TransitionPresetId = "whip_pan_left"
    duration_sec: float = Field(default=0.45, ge=0.2, le=1.2)
    fps: int = Field(default=30, ge=24, le=60)
    resolution: TransitionResolution = "1080p"
    sfx_style: TransitionSfxId = "auto"
    sfx_volume_db: float = Field(default=-9.0, ge=-24.0, le=0.0)
    accent_hex: str = "#F59E0B"
    seed: int = 42
    # Bright Flash Light customization controls
    flash_direction: FlashDirection = "bottom_to_top"
    flash_intensity: float = Field(default=1.0, ge=0.4, le=1.6)
    flash_softness: float = Field(default=0.55, ge=0.15, le=1.0)


class TransitionApplyRequest(BaseModel):
    """Apply a native (Tier A) or lightweight overlay (Tier B) transition to selected cuts or playhead."""

    job_id: str | None = None
    preset_id: TransitionPresetId = "whip_pan_left"
    # Native Tier A params
    duration_frames: int = Field(default=12, ge=2, le=90)
    alignment: Literal["left", "center", "right"] = "center"
    source_video_track: int = Field(default=1, ge=1, le=12)
    # Overlay Tier B params
    overlay_settings: OverlayTransitionSettings = Field(default_factory=OverlayTransitionSettings)
    overlay_video_track: int = Field(default=4, ge=2, le=12)
    overlay_audio_track: int = Field(default=3, ge=2, le=16)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    bin_name: str = "SilenceCut_Transitions"
    # Target cuts (empty + use_playhead=True places at current Resolve playhead for Tier B)
    cuts: list[TimelineCutPoint] = Field(default_factory=list)
    use_playhead: bool = False
    timeline_fps: float = Field(default=24.0, gt=0.0, le=120.0)
    dispatch_to_resolve: bool = True


class TransitionApplyResponse(BaseModel):
    """Result from applying Tier A native or Tier B overlay transitions."""

    job_id: str
    preset_id: TransitionPresetId
    tier: TransitionTier
    requested_cuts: int
    dispatched: bool = False
    mov_path: str | None = None
    mov_filename: str | None = None
    file_size_mb: float | None = None
    cached: bool | None = None
    has_audio: bool | None = None
    has_alpha: bool | None = None
    download_url: str | None = None
    sfx_preview_url: str | None = None
    resolve_payload: dict[str, Any] | None = None
    bridge_result: dict[str, Any] | None = None


class TransitionSfxPreviewRequest(BaseModel):
    """Preview synthesized transition SFX in the browser."""

    preset_id: TransitionPresetId = "whip_pan_left"
    sfx_style: TransitionSfxId = "auto"
    duration_sec: float = Field(default=0.45, ge=0.2, le=1.2)
    sfx_volume_db: float = Field(default=-9.0, ge=-24.0, le=0.0)
    seed: int = 42


class TransitionSfxPreviewResponse(BaseModel):
    audio_url: str
    sfx_style: str
    duration_sec: float
