"""Pydantic schemas for Tab 6 (Hand-Drawn Markings — 60 fps Muxed ProRes 4444 + Scratch SFX)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

MarkingStyleId = Literal[
    "double_ellipse",
    "single_ellipse",
    "highlighter_box",
    "underline_swoosh",
]

ScratchSoundId = Literal[
    "felt_marker",
    "ballpoint_pen",
    "chalk_pencil",
    "none",
]

ResolutionPreset = Literal["1080p", "720p"]


class MarkingStylePresetInfo(BaseModel):
    id: MarkingStyleId
    label: str
    description: str
    default_draw_ratio: float
    default_hold_ratio: float
    default_fade_ratio: float


class ScratchSoundPresetInfo(BaseModel):
    id: ScratchSoundId
    label: str
    description: str


class ColorPresetInfo(BaseModel):
    name: str
    hex: str
    hint: str


class MarkingsPresetsResponse(BaseModel):
    styles: list[MarkingStylePresetInfo]
    scratch_sounds: list[ScratchSoundPresetInfo]
    colors: list[ColorPresetInfo]


class MarkingRenderSettings(BaseModel):
    style: MarkingStyleId = "double_ellipse"
    color_hex: str = Field(default="#FF1E1E", pattern=r"^#[0-9A-Fa-f]{6}$")
    stroke_width: float = Field(default=14.0, ge=4.0, le=36.0)
    total_duration_sec: float = Field(default=3.0, ge=0.6, le=12.0)
    proportional_speed: bool = True
    draw_duration_sec: float = Field(default=0.95, ge=0.25, le=6.0)
    hold_duration_sec: float = Field(default=1.65, ge=0.0, le=8.0)
    fade_out_sec: float = Field(default=0.40, ge=0.0, le=2.0)
    fps: int = Field(default=60, ge=24, le=60)
    resolution: ResolutionPreset = "1080p"
    scratch_sound: ScratchSoundId = "felt_marker"
    scratch_volume_db: float = Field(default=-8.0, ge=-30.0, le=0.0)
    seed: int = Field(default=42, ge=1, le=9999)


class MarkingPlacementItem(BaseModel):
    offset_sec: float = Field(default=0.0, ge=0.0)
    label: str = "Hand Marking"


class MarkingRenderRequest(BaseModel):
    job_id: str | None = None
    settings: MarkingRenderSettings = Field(default_factory=MarkingRenderSettings)
    placements: list[MarkingPlacementItem] = Field(default_factory=list)
    use_playhead: bool = True
    dispatch_to_resolve: bool = False
    video_track_index: int = Field(default=3, ge=1, le=12)
    audio_track_index: int = Field(default=3, ge=1, le=12)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    bin_name: str = "SilenceCut_Markings"
    timeline_fps: float = Field(default=24.0, gt=0.0, le=120.0)


class MarkingRenderResponse(BaseModel):
    job_id: str
    mov_path: str
    mov_filename: str
    file_size_mb: float
    cached: bool
    width: int
    height: int
    fps: int
    duration_sec: float
    draw_duration_sec: float
    hold_duration_sec: float
    fade_out_sec: float
    has_audio: bool
    has_alpha: bool
    codec_name: str
    download_url: str
    audio_preview_url: str | None = None
    resolve_payload: dict[str, Any] | None = None
    dispatched: bool = False
    bridge_result: dict[str, Any] | None = None


class ScratchPreviewRequest(BaseModel):
    scratch_sound: ScratchSoundId = "felt_marker"
    draw_duration_sec: float = Field(default=0.95, ge=0.2, le=8.0)
    total_duration_sec: float = Field(default=3.0, ge=0.6, le=12.0)
    scratch_volume_db: float = Field(default=-8.0, ge=-30.0, le=0.0)
    style: MarkingStyleId = "double_ellipse"
    seed: int = Field(default=42, ge=1, le=9999)


class ScratchPreviewResponse(BaseModel):
    audio_url: str
    duration_sec: float
    draw_duration_sec: float
    scratch_sound: ScratchSoundId


class PlayheadInfoResponse(BaseModel):
    connected: bool
    timeline_name: str = ""
    timeline_fps: float = 24.0
    playhead_sec: float = 0.0
    timecode: str = "01:00:00:00"
    video_track_count: int = 1
    audio_track_count: int = 1
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    mark_duration_sec: float | None = None
