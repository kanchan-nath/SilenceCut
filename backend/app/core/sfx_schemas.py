"""Pydantic schemas for Phase 5 Auto-SFX catalog, planning, and voice-relative rendering."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SfxCategory = Literal["whoosh", "pop", "click", "riser", "hit", "ui", "ambient"]
SfxSyncMode = Literal["start", "peak"]
SfxDensity = Literal["subtle", "balanced", "energetic"]
SfxPlannerProvider = Literal["heuristic", "gemini", "ollama"]


class SfxAsset(BaseModel):
    """Indexed, silence-trimmed local SFX asset with peak-offset metadata."""

    id: str
    name: str
    category: SfxCategory
    source_path: str
    cached_wav_path: str
    sync_mode: SfxSyncMode
    duration_ms: int = Field(ge=0)
    trimmed_start_ms: int = Field(ge=0)
    trimmed_end_ms: int = Field(ge=0)
    peak_offset_ms: int = Field(ge=0)
    integrated_lufs: float
    peak_dbfs: float
    tags: list[str] = Field(default_factory=list)


class SfxCatalogResponse(BaseModel):
    """Response for catalog inspection and reindexing."""

    library_dir: str
    cache_dir: str
    total_assets: int
    by_category: dict[str, int] = Field(default_factory=dict)
    assets: list[SfxAsset] = Field(default_factory=list)


VisualCueKind = Literal["scene_cut", "motion_peak", "ui_popup", "impact_flash", "zoom_motion"]


class TimeInterval(BaseModel):
    """Simple [start_sec, end_sec] interval on the source clip or post-SilenceCut timeline."""

    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)


class VisualCue(BaseModel):
    """Detected visual scene change, localized UI/popup event, flash, or motion transition."""

    timestamp_sec: float = Field(ge=0.0)
    score: float = Field(ge=0.0, le=1.0)
    kind: VisualCueKind = "scene_cut"
    suggested_category: SfxCategory = "whoosh"
    reason: str = ""
    source_timestamp_sec: float | None = Field(default=None, ge=0.0)


class VisualCuesRequest(BaseModel):
    """Request to detect and classify visual scene events from a video file."""

    file_path: str
    scene_threshold: float = Field(default=0.30, ge=0.05, le=0.95)
    min_gap_sec: float = Field(default=1.0, ge=0.1, le=30.0)
    sample_fps: float = Field(default=4.0, ge=1.0, le=15.0)
    kept_segments: list[TimeInterval] = Field(default_factory=list)


class VisualCuesResponse(BaseModel):
    """Detected visual transition and scene-event timestamps."""

    file_path: str
    total_cues: int
    remapped_to_timeline: bool = False
    by_kind: dict[str, int] = Field(default_factory=dict)
    cues: list[VisualCue] = Field(default_factory=list)


class WordTimestampInput(BaseModel):
    """Word-level timestamp anchored to the post-SilenceCut timeline."""

    word: str
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)


class SfxCue(BaseModel):
    """Single planned SFX placement synchronized to Resolve timeline frames."""

    id: str
    timestamp_sec: float = Field(ge=0.0)
    category: SfxCategory
    asset_id: str
    asset_name: str
    cached_wav_path: str
    reason: str
    sync_mode: SfxSyncMode
    peak_offset_ms: int = Field(ge=0)
    duration_ms: int = Field(ge=0)
    overlap_speech: bool = False
    target_gain_db: float = 0.0
    track_index: int = Field(default=2, ge=2, le=8)
    record_frame: int = Field(default=86400, ge=0)
    rendered_wav_path: str | None = None


class SfxPlanRequest(BaseModel):
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    """Inputs for generating a synchronized, guardrail-filtered SFX plan."""

    words: list[WordTimestampInput] = Field(default_factory=list)
    visual_cues: list[VisualCue] = Field(default_factory=list)
    speech_intervals: list[TimeInterval] = Field(default_factory=list)
    cut_boundaries_sec: list[float] = Field(default_factory=list)
    script_text: str | None = None
    timeline_fps: float = Field(default=24.0, gt=0.0)
    timeline_start_frame: int = Field(default=86400, ge=0)
    dialogue_lufs: float = Field(default=-16.0, ge=-45.0, le=-5.0)
    density: SfxDensity = "balanced"
    global_gain_offset_db: float = Field(default=0.0, ge=-24.0, le=12.0)
    provider: SfxPlannerProvider = "heuristic"
    model: str | None = None


class SfxPlanResponse(BaseModel):
    """Planned SFX cues ready for UI preview or rendering."""

    provider_used: str
    dialogue_lufs: float
    catalog_count: int
    total_cues: int
    cues: list[SfxCue] = Field(default_factory=list)


class SfxRenderRequest(BaseModel):
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    """Render pre-leveled SFX WAVs for a job and build the Resolve bridge payload."""

    job_id: str = Field(min_length=1)
    cues: list[SfxCue] = Field(default_factory=list)
    dialogue_wav_path: str | None = None
    dialogue_lufs: float | None = Field(default=None, ge=-45.0, le=-5.0)
    timeline_fps: float = Field(default=24.0, gt=0.0)
    global_gain_offset_db: float = Field(default=0.0, ge=-24.0, le=12.0)
    bin_name: str = "SilenceCut_SFX"
    dispatch_to_resolve: bool = False


class ResolveSfxClipPayload(BaseModel):
    """Single audio clip placement entry for Resolve's apply_sfx command."""

    filePath: str
    trackIndex: int
    recordFrame: int
    offsetSec: float
    durationFrames: int
    durationMs: int
    category: SfxCategory
    label: str


class SfxRenderResponse(BaseModel):
    """Rendered voice-relative SFX files and Resolve bridge payload."""

    job_id: str
    dialogue_lufs: float
    output_dir: str
    rendered_count: int
    cues: list[SfxCue] = Field(default_factory=list)
    resolve_payload: dict = Field(default_factory=dict)
    dispatched: bool = False
    bridge_result: dict | None = None
