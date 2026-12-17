"""Pydantic schemas for Tab 12: Frame & Mask (Rounded Corners, Circular Facecam & PiP)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

MaskShapeType = Literal["rounded_rect", "circle", "ellipse", "pill"]
PopAnimationStyle = Literal["pop_scale", "smooth_zoom", "none"]
TargetScope = Literal["marked_range", "selected_clips", "entire_track"]


class FrameMaskParams(BaseModel):
    """Complete parametric configuration for shape mask, inner face pan/zoom, placement, and styling."""

    preset_id: str = Field(default="circular_facecam")
    shape_type: MaskShapeType = Field(default="circle")

    # Mask dimensions in normalized frame coordinates (0.10 .. 1.00)
    # For shape_type='circle', mask_height controls diameter and width is aspect-corrected automatically.
    mask_width: float = Field(default=0.80, ge=0.10, le=1.00)
    mask_height: float = Field(default=0.80, ge=0.10, le=1.00)
    lock_square: bool = Field(default=True)
    fit_to_source_aspect: bool = Field(default=False)
    source_aspect_ratio: float | None = Field(default=None, ge=0.25, le=4.0)

    # Corner radius / curviness in percent (0 = sharp 90deg, ~5.5 = MacBook Air 13.6" screen, 100 = full circle/pill)
    corner_radius_pct: float = Field(default=100.0, ge=0.0, le=100.0)
    soft_edge: float = Field(default=0.001, ge=0.0, le=0.05)

    # Optional Step-1 Source Crop (normalized fractions trimmed from each edge before Frame & Mask).
    # Ideal for 3840x1080 side-by-side OBS recordings (left=Facecam, right=macOS screen).
    source_crop_left: float = Field(default=0.0, ge=0.0, le=0.95)
    source_crop_right: float = Field(default=0.0, ge=0.0, le=0.95)
    source_crop_top: float = Field(default=0.0, ge=0.0, le=0.95)
    source_crop_bottom: float = Field(default=0.0, ge=0.0, le=0.95)

    # Inner video displacement (pan & zoom INSIDE the mask so face stays centered and never cut off)
    inner_pan_x: float = Field(default=0.0, ge=-0.50, le=0.50)
    inner_pan_y: float = Field(default=0.0, ge=-0.50, le=0.50)
    inner_zoom: float = Field(default=1.15, ge=0.50, le=3.50)

    # Outer screen placement in DaVinci Resolve (UI coords: pos_x 0=left..1=right, pos_y 0=top..1=bottom)
    pos_x: float = Field(default=0.84, ge=0.0, le=1.0)
    pos_y: float = Field(default=0.76, ge=0.0, le=1.0)
    outer_scale: float = Field(default=0.34, ge=0.10, le=1.50)

    # Optional border / outline ring
    border_enabled: bool = Field(default=True)
    border_color: str = Field(default="#FFFFFF")
    border_width_px: float = Field(default=6.0, ge=0.0, le=40.0)
    border_opacity: float = Field(default=0.95, ge=0.0, le=1.0)

    # Optional soft drop shadow
    shadow_enabled: bool = Field(default=True)
    shadow_opacity: float = Field(default=0.45, ge=0.0, le=1.0)
    shadow_blur: float = Field(default=0.035, ge=0.0, le=0.15)
    shadow_offset_x: float = Field(default=0.0, ge=-0.05, le=0.05)
    shadow_offset_y: float = Field(default=0.015, ge=-0.05, le=0.05)

    # Optional smooth pop-in / pop-out animation
    animation_enabled: bool = Field(default=True)
    animation_style: PopAnimationStyle = Field(default="pop_scale")
    pop_in_sec: float = Field(default=0.35, ge=0.05, le=2.0)
    pop_out_sec: float = Field(default=0.30, ge=0.05, le=2.0)


class FrameMaskPresetInfo(BaseModel):
    id: str
    name: str
    category: Literal["facecam", "screen", "creative"]
    tagline: str
    description: str
    params: FrameMaskParams


class FrameMaskClipInfo(BaseModel):
    clip_index: int
    name: str
    file_path: str = ""
    tl_start: float
    tl_end: float
    duration_sec: float
    src_start_frame: float = 0.0
    src_end_frame: float = 0.0
    clip_fps: float = 24.0
    source_width: int | None = None
    source_height: int | None = None
    in_marked_range: bool = True
    has_fusion_comp: bool = False
    has_frame_mask: bool = False
    is_image: bool = False


class FrameMaskContextResponse(BaseModel):
    connected: bool
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    timeline_start_frame: int = 0
    timeline_width: int = 1920
    timeline_height: int = 1080
    track_index: int = 2
    bg_track_index: int = 1
    video_track_count: int = 1
    playhead_sec: float = 0.0
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    clips: list[FrameMaskClipInfo] = Field(default_factory=list)
    bg_clip_name: str | None = None
    bg_clip_file_path: str | None = None
    auto_restored_clips: int = 0


class FrameMaskPreviewRequest(BaseModel):
    track_index: int = Field(default=2, ge=1, le=16)
    bg_track_index: int = Field(default=1, ge=0, le=16)
    clip_index: int | None = None
    sample_time_sec: float | None = None
    use_mark_in_out: bool = True
    include_background: bool = True
    job_id: str | None = None


class FrameMaskPreviewResponse(BaseModel):
    job_id: str
    timeline_width: int = 1920
    timeline_height: int = 1080
    sample_time_sec: float = 0.0
    fg_clip_name: str = ""
    fg_source_width: int | None = None
    fg_source_height: int | None = None
    bg_clip_name: str | None = None
    fg_preview_url: str
    bg_preview_url: str | None = None


class FrameMaskApplyRequest(BaseModel):
    track_index: int = Field(default=2, ge=1, le=16)
    scope: TargetScope = Field(default="marked_range")
    clip_indices: list[int] = Field(default_factory=list)
    use_mark_in_out: bool = Field(default=True)
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    timeline_fps: float = Field(default=24.0, ge=12.0, le=120.0)
    timeline_width: int = Field(default=1920, ge=320, le=7680)
    timeline_height: int = Field(default=1080, ge=240, le=4320)
    params: FrameMaskParams = Field(default_factory=FrameMaskParams)


class FrameMaskApplyResponse(BaseModel):
    track_index: int
    applied_clips: int
    skipped_clips: int
    scoped_to_mark_in_out: bool
    project_saved: bool | None = None
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str


class FrameMaskRemoveRequest(BaseModel):
    track_index: int = Field(default=2, ge=1, le=16)
    scope: TargetScope = Field(default="entire_track")
    clip_indices: list[int] = Field(default_factory=list)
    use_mark_in_out: bool = Field(default=False)
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


class FrameMaskRemoveResponse(BaseModel):
    track_index: int
    removed_clips: int
    project_saved: bool | None = None
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str
