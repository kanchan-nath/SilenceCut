"""Pydantic v2 contracts for SilenceCut API and Resolve bridge."""

from typing import Any, Literal
from pydantic import BaseModel, Field


class SilenceParams(BaseModel):
    noise_floor_db: float = Field(default=-36.0, ge=-70.0, le=-10.0)
    auto_noise_floor: bool = False
    vad_threshold: float = Field(default=0.45, ge=0.05, le=0.95)
    min_silence_ms: int = Field(default=300, ge=50, le=5000)
    min_speech_ms: int = Field(default=180, ge=30, le=2000)
    margin_before_ms: int = Field(default=100, ge=0, le=1000)
    margin_after_ms: int = Field(default=150, ge=0, le=1000)
    crossfade_frames: int = Field(default=0, ge=0, le=24)


class TimelineClipItem(BaseModel):
    clip_index: int
    media_pool_item_id: str
    name: str
    file_path: str
    tl_start: float
    tl_end: float
    src_start_frame: int
    src_end_frame: int
    clip_fps: float = Field(gt=0.0)


class TimelineSnapshot(BaseModel):
    project_name: str
    timeline_name: str
    timeline_fps: float = Field(gt=0.0)
    items: list[TimelineClipItem] = Field(default_factory=list)


class KeptSegment(BaseModel):
    index: int
    clip_index: int
    media_pool_item_id: str
    name: str
    file_path: str
    start_sec: float
    end_sec: float
    start_frame: int
    end_frame: int
    clip_fps: float


class SilenceAnalyzeRequest(BaseModel):
    source_mode: Literal["resolve_timeline", "file"] = "resolve_timeline"
    file_path: str | None = None
    fps: float = Field(default=24.0, gt=0.0)
    params: SilenceParams = Field(default_factory=SilenceParams)


class SilenceAnalyzeResponse(BaseModel):
    job_id: str
    timeline_name: str
    duration_sec: float
    kept_duration_sec: float
    removed_silence_sec: float
    fps: float
    kept_segments: list[KeptSegment]
    waveform_peaks: list[float]


class SilenceApplyRequest(BaseModel):
    new_timeline_name: str | None = None
    timeline_fps: float = Field(default=24.0, gt=0.0)
    kept_segments: list[KeptSegment]
    crossfade_frames: int = Field(default=0, ge=0, le=24)


class BridgeRegisterRequest(BaseModel):
    product: str = "DaVinci Resolve"
    version: str = ""
    project_name: str | None = None
    timeline_name: str | None = None
    timeline_fps: float | None = None


class BridgeCommandResponse(BaseModel):
    command_id: str | None = None
    action: str = "noop"
    payload: dict[str, Any] = Field(default_factory=dict)


class BridgeResultRequest(BaseModel):
    command_id: str
    ok: bool = True
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
