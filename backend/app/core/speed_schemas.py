"""Pydantic schemas for the native DaVinci Resolve Speed / Pacing (OTIO LinearTimeWarp) feature."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

SpeedScope = Literal["entire_timeline", "marked_range"]
ALLOWED_SPEED_FACTORS = (1.0, 1.25, 1.5)


class SpeedClipInfo(BaseModel):
    clip_index: int
    name: str
    tl_start: float
    tl_end: float
    duration_sec: float
    in_marked_range: bool = True


class SpeedContextResponse(BaseModel):
    connected: bool = False
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    video_track_index: int = 1
    audio_track_index: int = 1
    video_track_count: int = 1
    audio_track_count: int = 1
    total_duration_sec: float = 0.0
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    video_clips: list[SpeedClipInfo] = Field(default_factory=list)
    audio_clip_count: int = 0


class SpeedPreviewRequest(BaseModel):
    speed_factor: float = Field(default=1.25)
    scope: SpeedScope = "entire_timeline"
    video_track_index: int = Field(default=1, ge=1, le=16)
    audio_track_index: int = Field(default=1, ge=1, le=16)
    mark_in_sec: float | None = Field(default=None, ge=0.0)
    mark_out_sec: float | None = Field(default=None, ge=0.0)
    clips: list[SpeedClipInfo] = Field(default_factory=list)

    @field_validator("speed_factor")
    @classmethod
    def validate_speed_factor(cls, v: float) -> float:
        for allowed in ALLOWED_SPEED_FACTORS:
            if abs(float(v) - allowed) < 1e-4:
                return allowed
        raise ValueError("speed_factor must be one of 1.0, 1.25, or 1.5")


class SpeedPreviewResponse(BaseModel):
    speed_factor: float
    scope: SpeedScope
    original_duration_sec: float
    new_duration_sec: float
    time_saved_sec: float
    percent_saved: float
    affected_clips: int
    split_clips: int
    unchanged_clips: int
    summary: str


class SpeedApplyRequest(BaseModel):
    speed_factor: float = Field(default=1.25)
    scope: SpeedScope = "entire_timeline"
    video_track_index: int = Field(default=1, ge=1, le=16)
    audio_track_index: int = Field(default=1, ge=1, le=16)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = Field(default=None, ge=0.0)
    mark_out_sec: float | None = Field(default=None, ge=0.0)
    new_timeline_name: str | None = Field(default=None, max_length=120)

    @field_validator("speed_factor")
    @classmethod
    def validate_speed_factor(cls, v: float) -> float:
        for allowed in ALLOWED_SPEED_FACTORS:
            if abs(float(v) - allowed) < 1e-4:
                return allowed
        raise ValueError("speed_factor must be one of 1.0, 1.25, or 1.5")


class SpeedApplyResponse(BaseModel):
    source_timeline: str
    new_timeline_name: str
    speed_factor: float
    scope: SpeedScope
    video_track_index: int
    audio_track_index: int
    original_duration_sec: float
    new_duration_sec: float
    time_saved_sec: float
    retimed_video_clips: int
    retimed_audio_clips: int
    split_clips: int
    scoped_to_mark_in_out: bool
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    otio_path: str
    bridge_result: dict[str, Any] | None = None
    message: str
