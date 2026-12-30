"""Pydantic schemas for Track Split & Compound (V2 -> V3 Duplicate + Native Compound/Fusion Clips)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ClipWrapperType = Literal["compound", "fusion"]
DualStreamSplitMode = Literal[
    "auto",
    "right_on_source_left_on_target",
    "left_on_source_right_on_target",
    "off",
]


class CompoundSplitSettings(BaseModel):
    """Persisted user defaults for Track Split & Compound automation."""

    source_track: int = Field(default=2, ge=1, le=16)
    target_track: int = Field(default=3, ge=1, le=16)
    source_name: str = "macOS_screen"
    target_name: str = "facecam"
    clip_type: ClipWrapperType = "compound"
    duplicate_to_target: bool = True
    wrap_source: bool = True
    wrap_target: bool = True
    append_timeline_prefix: bool = False
    dual_stream_split_mode: DualStreamSplitMode = "auto"


class CompoundSplitSettingsUpdate(BaseModel):
    source_track: int | None = Field(default=None, ge=1, le=16)
    target_track: int | None = Field(default=None, ge=1, le=16)
    source_name: str | None = None
    target_name: str | None = None
    clip_type: ClipWrapperType | None = None
    duplicate_to_target: bool | None = None
    wrap_source: bool | None = None
    wrap_target: bool | None = None
    append_timeline_prefix: bool | None = None
    dual_stream_split_mode: DualStreamSplitMode | None = None


class CompoundTrackSummary(BaseModel):
    """Occupancy and Compound/Fusion clip status for a Resolve video track."""

    track_index: int = Field(ge=1)
    clip_count: int = 0
    clip_names: list[str] = Field(default_factory=list)
    is_locked: bool = False
    has_compound_clip: bool = False
    has_fusion_clip: bool = False
    ultrawide_clip_count: int = 0
    has_legacy_compound: bool = False


class CompoundClipEntry(BaseModel):
    """Inventory record for any Compound Clip or Fusion Clip in Resolve (timeline or Media Pool)."""

    media_id: str = ""
    name: str
    clip_type: str = "Compound"
    location: str = "media_pool"
    bin_path: str = "Master"
    track_index: int | None = None
    duration_sec: float = 0.0
    fps: float = 24.0
    width: int = 0
    height: int = 0
    is_lossless_split: bool = False


class CompoundSplitPlan(BaseModel):
    """Live dry-run preview of what Apply will do on the active timeline."""

    can_run: bool = False
    will_duplicate: bool = False
    will_wrap_source: bool = False
    will_wrap_target: bool = False
    source_already_compound: bool = False
    target_already_compound: bool = False
    detected_dual_stream: bool = False
    ultrawide_clip_count: int = 0
    legacy_crushed_warning: bool = False
    resolved_source_name: str = "macOS_screen"
    resolved_target_name: str = "facecam"
    summary: str = ""


class CompoundSplitContextResponse(BaseModel):
    connected: bool
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    timeline_width: int = 1920
    timeline_height: int = 1080
    video_track_count: int = 1
    tracks: list[CompoundTrackSummary] = Field(default_factory=list)
    compound_clips: list[CompoundClipEntry] = Field(default_factory=list)
    settings: CompoundSplitSettings = Field(default_factory=CompoundSplitSettings)
    plan: CompoundSplitPlan = Field(default_factory=CompoundSplitPlan)


class CompoundSplitApplyRequest(BaseModel):
    source_track: int = Field(default=2, ge=1, le=16)
    target_track: int = Field(default=3, ge=1, le=16)
    source_name: str = "macOS_screen"
    target_name: str = "facecam"
    clip_type: ClipWrapperType = "compound"
    duplicate_to_target: bool = True
    wrap_source: bool = True
    wrap_target: bool = True
    append_timeline_prefix: bool = False
    skip_if_already_compound: bool = True
    dual_stream_split_mode: DualStreamSplitMode = "auto"
    save_as_default: bool = False


class CompoundSplitApplyResponse(BaseModel):
    duplicated_clips: int = 0
    source_wrapped: bool = False
    target_wrapped: bool = False
    source_compound_name: str = ""
    target_compound_name: str = ""
    clip_type: ClipWrapperType = "compound"
    skipped_existing: bool = False
    preframed_source_clips: int = 0
    preframed_target_clips: int = 0
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str = ""


class CompoundSplitRemoveRequest(BaseModel):
    target_track: int = Field(default=3, ge=1, le=16)
    target_name: str = ""


class CompoundSplitRemoveResponse(BaseModel):
    removed_clips: int = 0
    target_track: int = 3
    bridge_result: dict[str, Any] = Field(default_factory=dict)
    message: str = ""
