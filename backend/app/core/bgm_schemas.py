"""Pydantic schemas for Phase 6 (Tab 4) Auto-BGM analysis, peak-sync arrangement, mixing, and Resolve export."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.sfx_schemas import TimeInterval

BgmPreset = Literal[
    "clean_commentary",
    "dynamic_youtube",
    "high_energy_shorts",
    "flat_lofi",
]

BgmSectionKind = Literal["non_peak", "build", "peak", "outro"]
BgmAnchorKind = Literal["hook", "sfx_hit", "broll_gap", "manual_peak"]


class BgmSection(BaseModel):
    """A contiguous bar-aligned musical section classified by energy."""

    index: int
    kind: BgmSectionKind
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(gt=0.0)
    avg_energy: float = Field(ge=0.0, le=1.0)
    bar_start: int = Field(ge=0)
    bar_end: int = Field(ge=0)


class BgmUploadResponse(BaseModel):
    """Response from uploading and analyzing a background music track."""

    job_id: str
    bgm_id: str
    filename: str
    raw_wav_path: str
    duration_sec: float = Field(gt=0.0)
    sample_rate: int = 48000
    bpm: float = Field(gt=0.0)
    beats_sec: list[float] = Field(default_factory=list)
    bars_sec: list[float] = Field(default_factory=list)
    energy_curve: list[float] = Field(default_factory=list)
    energy_hop_sec: float = 0.25
    sections: list[BgmSection] = Field(default_factory=list)
    peak_ratio: float = Field(default=0.0, ge=0.0, le=1.0)


class BgmMixSettings(BaseModel):
    """User-configurable Auto-BGM chunk leveling, arrangement, ducking, and vocal-pocket EQ parameters."""

    preset: BgmPreset = "dynamic_youtube"
    base_level_db: float = Field(default=-16.0, ge=-36.0, le=-4.0)
    duck_depth_db: float = Field(default=6.0, ge=0.0, le=20.0)
    duck_attack_ms: int = Field(default=60, ge=10, le=300)
    duck_release_ms: int = Field(default=500, ge=80, le=1500)
    duck_lookahead_ms: int = Field(default=80, ge=0, le=250)
    chunk_leveling_enabled: bool = True
    chunk_sec: float = Field(default=2.0, ge=0.5, le=8.0)
    vocal_pocket_eq: bool = True
    vocal_pocket_db: float = Field(default=-4.5, ge=-10.0, le=0.0)
    sfx_duck_enabled: bool = True
    sfx_duck_db: float = Field(default=3.0, ge=0.0, le=12.0)
    peak_sync_enabled: bool = True
    intro_fade_sec: float = Field(default=0.25, ge=0.0, le=4.0)
    outro_fade_sec: float = Field(default=1.8, ge=0.1, le=8.0)


class BgmAnchorInput(BaseModel):
    """Optional manual or detected video moment where a music peak should land."""

    timestamp_sec: float = Field(ge=0.0)
    kind: BgmAnchorKind = "manual_peak"
    label: str = ""
    priority: int = Field(default=3, ge=1, le=5)


class BgmArrangementSegment(BaseModel):
    """One bar-aligned slice of the source BGM placed on the video timeline."""

    index: int
    source_start_sec: float = Field(ge=0.0)
    source_end_sec: float = Field(gt=0.0)
    timeline_start_sec: float = Field(ge=0.0)
    timeline_end_sec: float = Field(gt=0.0)
    section_kind: BgmSectionKind
    crossfade_ms: int = Field(default=40, ge=0, le=250)
    reason: str = ""


class BgmSyncAnchor(BaseModel):
    """Record of how a BGM peak aligned to a video hook, SFX hit, or B-roll gap."""

    timeline_sec: float = Field(ge=0.0)
    bgm_source_sec: float = Field(ge=0.0)
    anchor_kind: BgmAnchorKind
    label: str = ""
    error_ms: float = 0.0


class BgmTimelineMarker(BaseModel):
    """Optional DaVinci Resolve timeline marker for BGM section changes."""

    timestamp_sec: float = Field(ge=0.0)
    frame_offset: int = Field(ge=0)
    color: str = "Purple"
    name: str
    note: str = ""


class BgmPlanRequest(BaseModel):
    """Request to plan a peak-synced BGM arrangement against voiceover and SFX."""

    job_id: str
    bgm_id: str
    raw_wav_path: str
    timeline_duration_sec: float = Field(gt=0.5)
    speech_intervals: list[TimeInterval] = Field(default_factory=list)
    sfx_timestamps_sec: list[float] = Field(default_factory=list)
    manual_anchors: list[BgmAnchorInput] = Field(default_factory=list)
    settings: BgmMixSettings = Field(default_factory=BgmMixSettings)
    timeline_fps: float = Field(default=24.0, gt=0.0)
    timeline_start_frame: int = 86400
    clamp_to_timeline: bool = True


class BgmPlanResponse(BaseModel):
    """Planned BGM arrangement + timeline energy and ducking curves for UI preview."""

    job_id: str
    bgm_id: str
    bpm: float
    timeline_duration_sec: float
    segments: list[BgmArrangementSegment]
    sync_anchors: list[BgmSyncAnchor]
    energy_curve_timeline: list[float]
    duck_gain_db_curve: list[float]
    curve_hop_sec: float = 0.25
    markers: list[BgmTimelineMarker] = Field(default_factory=list)


class BgmRenderRequest(BaseModel):
    """Request to splice, duck, EQ, render, and optionally send BGM to Resolve Track A4."""

    job_id: str
    bgm_id: str
    raw_wav_path: str
    timeline_duration_sec: float = Field(gt=0.5)
    segments: list[BgmArrangementSegment]
    speech_intervals: list[TimeInterval] = Field(default_factory=list)
    sfx_timestamps_sec: list[float] = Field(default_factory=list)
    dialogue_wav_path: str | None = None
    dialogue_lufs: float | None = None
    settings: BgmMixSettings = Field(default_factory=BgmMixSettings)
    timeline_fps: float = Field(default=24.0, gt=0.0)
    timeline_start_frame: int = 86400
    track_index: int = Field(default=4, ge=2, le=12)
    bin_name: str = "SilenceCut_BGM"
    replace_existing: bool = True
    add_markers: bool = True
    markers: list[BgmTimelineMarker] = Field(default_factory=list)
    clamp_to_timeline: bool = True
    build_preview_mix: bool = True
    dispatch_to_resolve: bool = False


class BgmRenderResponse(BaseModel):
    """Result of rendering the synced BGM WAV (and optional Resolve Track A4 placement)."""

    job_id: str
    bgm_id: str
    dialogue_lufs: float
    bgm_lufs: float
    rendered_bgm_path: str
    preview_mix_path: str | None = None
    duration_sec: float
    resolve_payload: dict[str, Any]
    dispatched: bool = False
    bridge_result: dict[str, Any] | None = None
