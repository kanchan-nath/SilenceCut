"""Pydantic v2 contracts for SilenceCut API, captions, and Resolve bridge."""

from typing import Any, Literal
from pydantic import BaseModel, Field

WhisperModelKey = Literal["tiny", "base", "small", "large-v3-turbo-q4"]


class WordTiming(BaseModel):
    text: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    original_text: str | None = None
    corrected_by: Literal["none", "glossary", "script_snap", "ai_proofread", "user"] = "none"
    suggestions: list[str] = Field(default_factory=list)


class SilenceParams(BaseModel):
    mode: Literal["vad_fast", "shorts_ai"] = "vad_fast"
    preset: Literal["custom", "shorts_tight", "balanced", "podcast"] = "shorts_tight"
    noise_floor_db: float = Field(default=-36.0, ge=-70.0, le=-10.0)
    auto_noise_floor: bool = False
    vad_threshold: float = Field(default=0.45, ge=0.05, le=0.95)
    min_silence_ms: int = Field(default=300, ge=50, le=5000)
    min_speech_ms: int = Field(default=180, ge=30, le=2000)
    margin_before_ms: int = Field(default=100, ge=0, le=1000)
    margin_after_ms: int = Field(default=150, ge=0, le=1000)
    crossfade_frames: int = Field(default=0, ge=0, le=24)
    suppress_breaths: bool = True
    prevent_margin_merge: bool = True
    preserve_emotional_beats: bool = True
    emotional_beat_ms: int = Field(default=280, ge=120, le=600)
    remove_fillers: bool = True
    asr_model_key: WhisperModelKey = "small"
    language: str | None = None


class PauseDecision(BaseModel):
    index: int = Field(ge=0)
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    duration_sec: float = Field(ge=0.0)
    action: Literal["cut", "emotional_beat", "breath_cut", "filler_cut"]
    kept_beat_ms: int = Field(default=0, ge=0)
    reason: str = ""
    before_text: str = ""
    after_text: str = ""
    emotion_score: float = Field(default=0.0, ge=0.0, le=1.0)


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


class TimelineAudioClipItem(BaseModel):
    track_index: int = Field(default=1, ge=1)
    clip_index: int = 0
    media_pool_item_id: str = ""
    name: str
    file_path: str
    tl_start: float
    tl_end: float
    src_start_frame: int = 0
    src_end_frame: int = 0
    clip_fps: float = Field(default=24.0, gt=0.0)


class TimelineSnapshot(BaseModel):
    project_name: str
    timeline_name: str
    timeline_fps: float = Field(gt=0.0)
    track_index: int = 1
    video_track_count: int = 1
    audio_track_count: int = 0
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    items: list[TimelineClipItem] = Field(default_factory=list)
    audio_items: list[TimelineAudioClipItem] = Field(default_factory=list)


class MarkInOutResponse(BaseModel):
    connected: bool = True
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    duration_sec: float = 0.0
    video_track_count: int = 1
    audio_track_count: int = 1
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    mark_duration_sec: float | None = None
    playhead_sec: float = 0.0


class TimelineTranscribeRequest(BaseModel):
    audio_track_index: int = Field(default=1, ge=1, le=16)
    model_key: WhisperModelKey = "small"
    language: str | None = None
    low_power_mode: bool = False


class TimelineTranscribeWord(BaseModel):
    word: str
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)


class TimelineTranscribeResponse(BaseModel):
    text: str
    words: list[TimelineTranscribeWord] = Field(default_factory=list)
    duration_sec: float = Field(ge=0.0)
    language: str = "en"
    audio_track_index: int = 1
    timeline_name: str = ""
    clips_transcribed: int = 0
    model_key: str = "small"
    warnings: list[str] = Field(default_factory=list)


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
    track_index: int = Field(default=1, ge=1, le=16)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    preserve_outside_range: bool = True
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
    mode_used: str = "vad_fast"
    fallback_reason: str | None = None
    effective_noise_floor_db: float = -36.0
    pause_decisions: list[PauseDecision] = Field(default_factory=list)
    emotional_beats_count: int = 0
    breaths_removed_count: int = 0
    fillers_removed_count: int = 0
    words: list[WordTiming] = Field(default_factory=list)
    scoped_to_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    preserve_outside_range: bool = True


class SilenceApplyRequest(BaseModel):
    new_timeline_name: str | None = None
    timeline_fps: float = Field(default=24.0, gt=0.0)
    kept_segments: list[KeptSegment]
    crossfade_frames: int = Field(default=0, ge=0, le=24)


class CloseGapsRequest(BaseModel):
    video_track_index: int = Field(default=1, ge=1, le=16)
    audio_track_index: int = Field(default=1, ge=1, le=16)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


# ---------------------------------------------------------------------------
# Phase 2: Local Transcription & OGraf Pop-Up Captions
# ---------------------------------------------------------------------------


class ChunkingParams(BaseModel):
    max_words_per_cue: int = Field(default=3, ge=1, le=8)
    max_chars_per_cue: int = Field(default=26, ge=8, le=64)
    max_pause_gap_ms: int = Field(default=350, ge=80, le=2000)
    break_on_punctuation: bool = True
    voice_sync_smoothing: bool = True
    sync_offset_ms: int = Field(default=0, ge=-250, le=250)


CaptionPresetName = Literal[
    "hormozi_pop",
    "clean_box",
    "minimal_glow",
    "word_reveal",
    "center_punch",
]
CaptionSfxStyle = Literal["soft_pop", "bubble_pop", "crisp_tick", "whoosh_pop"]


class CaptionStyle(BaseModel):
    preset: CaptionPresetName = "hormozi_pop"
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


class CaptionSyncStats(BaseModel):
    avg_wpm: float = 0.0
    min_word_ms: int = 0
    max_word_ms: int = 0
    repaired_words_count: int = 0
    sync_score: int = 100


class WordCorrection(BaseModel):
    word_index: int = Field(ge=0)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    original_text: str
    corrected_text: str
    source: Literal["glossary", "script_snap", "ai_proofread"]
    confidence_before: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = ""


class AccuracyPipelineParams(BaseModel):
    speech_clarity_filter: bool = True
    topic: str | None = None
    glossary: list[str] = Field(default_factory=list)
    reference_script: str | None = None
    enable_ai_proofread: bool = False
    low_confidence_threshold: float = Field(default=0.72, ge=0.3, le=0.95)


class AccuracyPipelineReport(BaseModel):
    clarity_filter_applied: bool = False
    initial_prompt_used: str | None = None
    glossary_fixes: int = 0
    script_snap_fixes: int = 0
    ai_proofread_fixes: int = 0
    ai_proofread_used: bool = False
    ai_proofread_model: str | None = None
    ai_proofread_note: str | None = None
    low_confidence_count: int = 0
    corrections: list[WordCorrection] = Field(default_factory=list)


class CaptionTranscribeRequest(BaseModel):
    source_mode: Literal["resolve_timeline", "file"] = "resolve_timeline"
    file_path: str | None = None
    model_key: WhisperModelKey = "large-v3-turbo-q4"
    language: str | None = None
    fps: float = Field(default=24.0, gt=0.0)
    low_power_mode: bool = False
    audio_track_index: int = Field(default=0, ge=0, le=16)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    chunking: ChunkingParams = Field(default_factory=ChunkingParams)
    accuracy: AccuracyPipelineParams = Field(default_factory=AccuracyPipelineParams)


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
    sync_stats: CaptionSyncStats = Field(default_factory=CaptionSyncStats)
    accuracy_report: AccuracyPipelineReport = Field(default_factory=AccuracyPipelineReport)
    single_pass_stitched: bool = False
    clips_stitched: int = 1
    low_power_mode: bool = False


class CaptionProofreadRequest(BaseModel):
    words: list[WordTiming]
    chunking: ChunkingParams = Field(default_factory=ChunkingParams)
    accuracy: AccuracyPipelineParams = Field(default_factory=AccuracyPipelineParams)


class CaptionProofreadResponse(BaseModel):
    words: list[WordTiming]
    cues: list[CaptionCue]
    sync_stats: CaptionSyncStats = Field(default_factory=CaptionSyncStats)
    accuracy_report: AccuracyPipelineReport = Field(default_factory=AccuracyPipelineReport)


class CaptionRechunkRequest(BaseModel):
    words: list[WordTiming]
    chunking: ChunkingParams = Field(default_factory=ChunkingParams)


class CaptionRechunkResponse(BaseModel):
    cues: list[CaptionCue]
    sync_stats: CaptionSyncStats = Field(default_factory=CaptionSyncStats)


class SelectiveSrtParseRequest(BaseModel):
    srt_text: str
    sync_offset_ms: int = Field(default=0, ge=-500, le=500)
    min_cue_ms: int = Field(default=150, ge=80, le=1000)


class SelectiveSrtParseResponse(BaseModel):
    cues: list[CaptionCue]
    words: list[WordTiming]
    total_cues: int = 0
    total_words: int = 0
    span_start_ms: int = 0
    span_end_ms: int = 0
    warnings: list[str] = Field(default_factory=list)


class CaptionApplyRequest(BaseModel):
    cues: list[CaptionCue]
    style: CaptionStyle = Field(default_factory=CaptionStyle)
    track_index: int = Field(default=2, ge=1, le=16)
    timeline_fps: float = Field(default=24.0, gt=0.0)
    ograf_path: str | None = None
    enable_pop_sfx: bool = False
    sfx_track_index: int = Field(default=3, ge=2, le=12)
    sfx_style: CaptionSfxStyle = "soft_pop"
    sfx_volume_db: float = Field(default=-12.0, ge=-30.0, le=0.0)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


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
