"""Pydantic schemas for Tab 8 (Audio Effects — Clip & Region Creative Fairlight-Style FX)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

AudioFxId = Literal[
    "telephone",
    "vintage_radio",
    "muffled_underwater",
    "echo_slapback",
    "cinematic_reverb",
    "pitch_shift",
    "megaphone",
    "digital_glitch",
    "lofi_tape",
]

AudioFxSourceMode = Literal["resolve_clips", "resolve_range", "file"]


class AudioFxStepModel(BaseModel):
    """A single effect slot inside a stackable Audio FX chain (max 3 slots)."""

    effect_id: AudioFxId
    enabled: bool = True
    intensity: float = Field(default=0.7, ge=0.0, le=1.0)
    mix: float = Field(default=0.85, ge=0.0, le=1.0)
    delay_ms: float = Field(default=220.0, ge=30.0, le=1200.0)
    decay: float = Field(default=0.45, ge=0.05, le=0.9)
    semitones: float = Field(default=-3.0, ge=-12.0, le=12.0)
    cutoff_hz: float = Field(default=550.0, ge=180.0, le=4000.0)


class AudioFxPresetInfo(BaseModel):
    """Metadata and default chain for a 1-click Fairlight-style Audio FX preset."""

    id: AudioFxId
    label: str
    category: str
    description: str
    use_case: str
    default_step: AudioFxStepModel


class AudioFxChainSettingsModel(BaseModel):
    """Complete stackable Audio FX chain plus anti-click edge fades and output trim."""

    preset_id: str = "telephone"
    steps: list[AudioFxStepModel] = Field(default_factory=list, max_length=3)
    fade_in_ms: float = Field(default=15.0, ge=0.0, le=2000.0)
    fade_out_ms: float = Field(default=15.0, ge=0.0, le=2000.0)
    output_gain_db: float = Field(default=0.0, ge=-12.0, le=12.0)


class TimelineAudioClipInfo(BaseModel):
    """A single clip inspected on a DaVinci Resolve audio track."""

    clip_index: int
    name: str
    file_path: str
    tl_start: float
    tl_end: float
    duration_sec: float
    src_start_frame: float = 0.0
    src_end_frame: float = 0.0
    clip_fps: float = 24.0


class AudioFxClipsResponse(BaseModel):
    """List of clips on a DaVinci Resolve audio track for selective FX application."""

    connected: bool
    timeline_name: str = ""
    timeline_fps: float = 24.0
    track_index: int = 1
    audio_track_count: int = 1
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    clips: list[TimelineAudioClipInfo] = Field(default_factory=list)


class AudioFxProcessRequest(BaseModel):
    """Render and optionally place processed creative Audio FX clips in DaVinci Resolve."""

    job_id: str | None = None
    source_mode: AudioFxSourceMode = "resolve_clips"
    file_path: str | None = None
    source_audio_track: int = Field(default=1, ge=1, le=16)
    selected_clip_indices: list[int] = Field(default_factory=list)
    range_start_sec: float = Field(default=0.0, ge=0.0)
    range_end_sec: float = Field(default=5.0, gt=0.0)
    settings: AudioFxChainSettingsModel = Field(default_factory=AudioFxChainSettingsModel)
    target_audio_track: int = Field(default=6, ge=2, le=16)
    bin_name: str = "SilenceCut_AudioFX"
    mute_original_clips: bool = False
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    replace_existing: bool = True
    dispatch_to_resolve: bool = False
    timeline_fps: float = Field(default=24.0, gt=0.0, le=120.0)


class AudioFxRenderedClipResult(BaseModel):
    """Result for one processed clip or time range."""

    clip_index: int | None = None
    label: str
    offset_sec: float
    duration_sec: float
    output_wav_path: str
    preview_url: str
    raw_preview_url: str
    filter_chain: str
    rms_before_db: float
    rms_after_db: float


class AudioFxProcessResponse(BaseModel):
    """Response from Audio FX processing and optional Resolve bridge placement."""

    job_id: str
    clips: list[AudioFxRenderedClipResult]
    dispatched: bool = False
    resolve_payload: dict[str, Any] | None = None
    bridge_result: dict[str, Any] | None = None
