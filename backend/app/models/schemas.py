"""Pydantic v2 contracts for SilenceCut API, captions, and Resolve bridge."""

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


# ---------------------------------------------------------------------------
# Phase 2: Local Transcription & OGraf Pop-Up Captions
# ---------------------------------------------------------------------------


class WordTiming(BaseModel):
    text: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class ChunkingParams(BaseModel):
    max_words_per_cue: int = Field(default=3, ge=1, le=8)
    max_chars_per_cue: int = Field(default=26, ge=8, le=64)
    max_pause_gap_ms: int = Field(default=350, ge=80, le=2000)
    break_on_punctuation: bool = True


class CaptionStyle(BaseModel):
    preset: Literal["hormozi_pop", "clean_box", "minimal_glow"] = "hormozi_pop"
    font_size: int = Field(default=76, ge=24, le=160)
    base_color: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    highlight_color: str = Field(default="#ffe600", pattern=r"^#[0-9a-fA-F]{6}$")
    stroke_color: str = Field(default="#000000", pattern=r"^#[0-9a-fA-F]{6}$")
    stroke_width: int = Field(default=5, ge=0, le=16)
    box_enabled: bool = False
    box_color: str = Field(default="#111827", pattern=r"^#[0-9a-fA-F]{6}$")
    y_percent: int = Field(default=76, ge=10, le=90)
    pop_intensity: float = Field(default=1.12, ge=1.0, le=1.35)
    uppercase: bool = True


class CaptionCue(BaseModel):
    index: int = Field(ge=0)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    text: str
    words: list[WordTiming] = Field(default_factory=list)


class CaptionTranscribeRequest(BaseModel):
    source_mode: Literal["resolve_timeline", "file"] = "resolve_timeline"
    file_path: str | None = None
    model_key: Literal["small", "large-v3-turbo-q4"] = "small"
    language: str | None = None
    fps: float = Field(default=24.0, gt=0.0)
    chunking: ChunkingParams = Field(default_factory=ChunkingParams)


class CaptionTranscribeResponse(BaseModel):
    job_id: str
    timeline_name: str
    model_key: str
    model_repo: str
    language: str
    duration_sec: float
    fps: float
    words: list[WordTiming]
    cues: list[CaptionCue]
    warning: str | None = None


class CaptionRechunkRequest(BaseModel):
    words: list[WordTiming]
    chunking: ChunkingParams = Field(default_factory=ChunkingParams)


class CaptionRechunkResponse(BaseModel):
    cues: list[CaptionCue]


class CaptionApplyRequest(BaseModel):
    cues: list[CaptionCue]
    style: CaptionStyle = Field(default_factory=CaptionStyle)
    track_index: int = Field(default=2, ge=1, le=8)
    timeline_fps: float = Field(default=24.0, gt=0.0)
    ograf_path: str | None = None


# ---------------------------------------------------------------------------
# Resolve Bridge Contracts
# ---------------------------------------------------------------------------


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
