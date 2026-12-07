"""Pydantic schemas for Tab 3: Dynamic Zoom (Native Fusion Compound-Clip / Track Zoom)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

ZoomPattern = Literal["hold_zoom_hold", "continuous_breathe", "punch_ease"]
ZoomEasing = Literal["smootherstep", "cosine", "smoothstep"]
ZoomEdgeMode = Literal["Duplicate", "Mirror", "Canvas"]
DynamicZoomScope = Literal["entire_track", "marked_range", "selected_clips"]


class DynamicZoomParams(BaseModel):
    """Customizable parameters for smooth dynamic zoom-in / zoom-out cycles."""

    preset_id: str = Field(default="creator_hold_zoom")
    pattern: ZoomPattern = Field(default="hold_zoom_hold")
    easing: ZoomEasing = Field(default="smootherstep")
    min_zoom: float = Field(default=1.00, ge=1.00, le=1.15)
    max_zoom: float = Field(default=1.08, ge=1.01, le=1.25)
    hold_out_sec: float = Field(default=2.0, ge=0.0, le=15.0)
    zoom_in_sec: float = Field(default=1.6, ge=0.25, le=12.0)
    hold_in_sec: float = Field(default=1.2, ge=0.0, le=15.0)
    zoom_out_sec: float = Field(default=1.6, ge=0.25, le=12.0)
    cycle_sec: float = Field(default=7.0, ge=1.5, le=30.0)
    start_delay_sec: float = Field(default=0.0, ge=0.0, le=30.0)
    center_x: float = Field(default=0.50, ge=0.20, le=0.80)
    center_y: float = Field(default=0.54, ge=0.20, le=0.80)
    edge_mode: ZoomEdgeMode = Field(default="Duplicate")

    @model_validator(mode="after")
    def _ensure_max_exceeds_min(self) -> "DynamicZoomParams":
        if self.max_zoom <= self.min_zoom:
            self.max_zoom = round(min(1.25, self.min_zoom + 0.02), 3)
        return self


class DynamicZoomPresetInfo(BaseModel):
    id: str
    name: str
    tagline: str
    description: str
    params: DynamicZoomParams


class DynamicZoomCurvePoint(BaseModel):
    time_sec: float
    zoom: float
    phase: str


class DynamicZoomPreviewRequest(BaseModel):
    params: DynamicZoomParams = Field(default_factory=DynamicZoomParams)
    fps: float = Field(default=24.0, ge=12.0, le=120.0)
    preview_duration_sec: float = Field(default=14.0, ge=2.0, le=60.0)
    sample_count: int = Field(default=120, ge=24, le=400)


class DynamicZoomPreviewResponse(BaseModel):
    total_cycle_sec: float
    fusion_expression: str
    points: list[DynamicZoomCurvePoint] = Field(default_factory=list)


class DynamicZoomClipInfo(BaseModel):
    clip_index: int
    name: str
    tl_start: float
    tl_end: float
    duration_sec: float
    in_marked_range: bool = True
    has_fusion_comp: bool = False
    has_dynamic_zoom: bool = False


class DynamicZoomContextResponse(BaseModel):
    connected: bool = False
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    track_index: int = 1
    video_track_count: int = 1
    total_duration_sec: float = 0.0
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    clips: list[DynamicZoomClipInfo] = Field(default_factory=list)


class DynamicZoomApplyRequest(BaseModel):
    track_index: int = Field(default=1, ge=1, le=16)
    scope: DynamicZoomScope = Field(default="entire_track")
    clip_indices: list[int] = Field(default_factory=list)
    use_mark_in_out: bool = Field(default=False)
    mark_in_sec: float | None = Field(default=None)
    mark_out_sec: float | None = Field(default=None)
    timeline_fps: float = Field(default=24.0, ge=12.0, le=120.0)
    params: DynamicZoomParams = Field(default_factory=DynamicZoomParams)


class DynamicZoomApplyResponse(BaseModel):
    track_index: int
    applied_clips: int
    skipped_clips: int = 0
    scoped_to_mark_in_out: bool = False
    total_cycle_sec: float
    fusion_expression: str
    bridge_result: dict | None = None
    message: str


class DynamicZoomRemoveRequest(BaseModel):
    track_index: int = Field(default=1, ge=1, le=16)
    scope: DynamicZoomScope = Field(default="entire_track")
    clip_indices: list[int] = Field(default_factory=list)
    use_mark_in_out: bool = Field(default=False)
    mark_in_sec: float | None = Field(default=None)
    mark_out_sec: float | None = Field(default=None)


class DynamicZoomRemoveResponse(BaseModel):
    track_index: int
    removed_clips: int
    bridge_result: dict | None = None
    message: str
