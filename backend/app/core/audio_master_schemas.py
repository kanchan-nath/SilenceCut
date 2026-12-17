"""Pydantic v2 schemas for Step 13: Final Audio Master (non-destructive duplicated-timeline mastering)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, model_validator


def _normalize_audio_role(value: Any) -> Any:
    """Map legacy role names ('sfx', 'broll') cleanly to the granular 4-layer SFX/BGM roles."""
    if isinstance(value, str):
        v = value.strip().lower()
        if v == "sfx":
            return "script_sfx"
        if v == "broll":
            return "broll_sfx"
    return value


AudioRole = Annotated[
    Literal[
        "voiceover",
        "script_sfx",
        "broll_sfx",
        "icon_sfx",
        "bgm",
        "ambience",
        "ignore",
    ],
    BeforeValidator(_normalize_audio_role),
]

AudioMasterPresetId = Literal[
    "youtube_punchy",
    "shorts_energetic",
    "cinematic_story",
    "podcast_clean",
    "custom",
]

AudioMasterOutputMode = Literal[
    "in_place_duplicated_timeline",
    "per_role_stems",
    "single_master",
]


class AudioMasterPresetInfo(BaseModel):
    id: AudioMasterPresetId
    name: str
    description: str
    voiceover_target_lufs: float
    script_sfx_rel_db: float
    icon_sfx_rel_db: float
    broll_sfx_rel_db: float
    ambience_rel_db: float
    bgm_rel_db: float
    broll_sfx_duck_under_vo_db: float
    ambience_duck_under_vo_db: float
    bgm_duck_under_vo_db: float
    bgm_duck_under_sfx_db: float
    bgm_vocal_pocket_db: float = 3.5
    ceiling_dbfs: float = -1.0


class AudioMasterMixSettings(BaseModel):
    preset: AudioMasterPresetId = "youtube_punchy"
    # Anchor mode: True = use A1's real measured loudness as the anchor and keep A1 untouched
    use_measured_vo_anchor: bool = True
    keep_vo_untouched: bool = True
    voiceover_target_lufs: float = Field(default=-14.0, ge=-24.0, le=-9.0)
    # Relative targets in dB with respect to A1 Voiceover anchor (negative = quieter than VO)
    script_sfx_rel_db: float = Field(default=-6.0, ge=-24.0, le=3.0)
    icon_sfx_rel_db: float = Field(default=-8.0, ge=-24.0, le=3.0)
    broll_sfx_rel_db: float = Field(default=-7.5, ge=-24.0, le=0.0)
    ambience_rel_db: float = Field(default=-15.0, ge=-30.0, le=-4.0)
    # BGM swell target when VO pauses (-8.5 dB); ducks smoothly by bgm_duck_under_vo_db (-3.0 dB -> -11.5 dB under VO)
    bgm_rel_db: float = Field(default=-8.5, ge=-30.0, le=-4.0)
    # Smooth continuous VO-following ducking depths (positive dB = max duck under loud VO/SFX)
    broll_sfx_duck_under_vo_db: float = Field(default=3.0, ge=0.0, le=15.0)
    ambience_duck_under_vo_db: float = Field(default=3.5, ge=0.0, le=15.0)
    bgm_duck_under_vo_db: float = Field(default=3.0, ge=0.0, le=18.0)
    bgm_duck_under_sfx_db: float = Field(default=1.5, ge=0.0, le=12.0)
    # Focused 1.8 kHz speech-band EQ pocket carved out of BGM so BGM stays clearly audible without masking voice
    bgm_vocal_pocket_db: float = Field(default=2.5, ge=0.0, le=8.0)
    duck_attack_ms: float = Field(default=45.0, ge=10.0, le=250.0)
    duck_release_ms: float = Field(default=320.0, ge=80.0, le=1200.0)
    # Per-clip leveling safety rails
    max_clip_boost_db: float = Field(default=18.0, ge=0.0, le=30.0)
    max_clip_cut_db: float = Field(default=24.0, ge=0.0, le=36.0)
    ceiling_dbfs: float = Field(default=-1.0, ge=-3.0, le=-0.1)

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_field_names(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if "sfx_rel_db" in out and "script_sfx_rel_db" not in out:
            out["script_sfx_rel_db"] = out.pop("sfx_rel_db")
        if "broll_rel_db" in out and "broll_sfx_rel_db" not in out:
            out["broll_sfx_rel_db"] = out.pop("broll_rel_db")
        if "broll_duck_under_vo_db" in out and "broll_sfx_duck_under_vo_db" not in out:
            out["broll_sfx_duck_under_vo_db"] = out.pop("broll_duck_under_vo_db")
        return out


class AudioMasterClipInfo(BaseModel):
    clip_id: str
    track_index: int
    clip_index: int
    name: str
    file_path: str
    tl_start: float
    tl_end: float
    tl_start_frame: int = 0
    tl_end_frame: int = 0
    duration_sec: float
    src_start_frame: int = 0
    src_end_frame: int = 0
    clip_fps: float = 24.0
    enabled: bool = True
    # Measurement
    measured: bool = False
    is_transient: bool = False
    raw_lufs: float = -70.0
    raw_peak_dbfs: float = -70.0
    # Per-clip leveling calculation
    role: AudioRole = "ignore"
    target_lufs: float = -14.0
    auto_gain_db: float = 0.0
    user_trim_db: float = Field(default=0.0, ge=-18.0, le=18.0)
    final_gain_db: float = 0.0
    predicted_lufs: float = -70.0
    predicted_peak_dbfs: float = -70.0
    peak_limited: bool = False
    keep_untouched: bool = False
    skip: bool = False
    note: str = ""


class AudioMasterTrackInfo(BaseModel):
    track_index: int
    track_name: str
    enabled: bool = True
    role: AudioRole = "ignore"
    detected_role: AudioRole = "ignore"
    detection_reason: str = ""
    clip_count: int = 0
    avg_raw_lufs: float = -70.0
    min_raw_lufs: float = -70.0
    max_raw_lufs: float = -70.0
    clips: list[AudioMasterClipInfo] = Field(default_factory=list)


class AudioMasterScanRequest(BaseModel):
    settings: AudioMasterMixSettings = Field(default_factory=AudioMasterMixSettings)
    include_disabled_tracks: bool = True
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


class AudioMasterScanResponse(BaseModel):
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    timeline_duration_sec: float = 0.0
    audio_track_count: int = 0
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    scoped_to_mark_in_out: bool = False
    total_clips: int = 0
    measured_clips: int = 0
    vo_anchor_lufs: float | None = None
    tracks: list[AudioMasterTrackInfo] = Field(default_factory=list)
    settings: AudioMasterMixSettings = Field(default_factory=AudioMasterMixSettings)


class AudioMasterClipOverride(BaseModel):
    clip_id: str
    user_trim_db: float = Field(default=0.0, ge=-18.0, le=18.0)
    skip: bool = False


class AudioMasterRenderRequest(BaseModel):
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    timeline_duration_sec: float = 0.0
    vo_anchor_lufs: float | None = None
    tracks: list[AudioMasterTrackInfo]
    settings: AudioMasterMixSettings = Field(default_factory=AudioMasterMixSettings)
    clip_overrides: list[AudioMasterClipOverride] = Field(default_factory=list)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


class AudioMasterClipArtifact(BaseModel):
    clip_id: str
    track_index: int
    clip_index: int
    role: AudioRole
    name: str
    filename: str
    file_path: str
    tl_start: float
    tl_end: float
    tl_start_frame: int = 0
    tl_end_frame: int = 0
    duration_sec: float
    final_gain_db: float = 0.0
    ducking_applied: bool = False
    max_duck_db: float = 0.0


class AudioMasterStemArtifact(BaseModel):
    role: AudioRole
    label: str
    filename: str
    file_path: str
    audio_url: str
    clip_count: int
    target_lufs: float
    measured_lufs: float
    peak_dbfs: float
    ducking_applied: bool = False
    max_duck_db: float = 0.0


class AudioMasterRenderResponse(BaseModel):
    job_id: str
    project_name: str = ""
    timeline_name: str = ""
    timeline_duration_sec: float = 0.0
    vo_anchor_lufs: float = -14.0
    total_clips_leveled: int = 0
    rendered_clips: list[AudioMasterClipArtifact] = Field(default_factory=list)
    stems: list[AudioMasterStemArtifact] = Field(default_factory=list)
    final_mix: AudioMasterStemArtifact
    tracks: list[AudioMasterTrackInfo] = Field(default_factory=list)
    settings: AudioMasterMixSettings = Field(default_factory=AudioMasterMixSettings)


class AudioMasterApplyRequest(BaseModel):
    job_id: str
    output_mode: AudioMasterOutputMode = "in_place_duplicated_timeline"
    duplicate_timeline: bool = True
    new_timeline_suffix: str = "AudioMaster"
    mute_source_tracks: bool = True
    replace_existing: bool = True
    source_track_indices: list[int] = Field(default_factory=list)
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    rendered_clips: list[AudioMasterClipArtifact] = Field(default_factory=list)
    stems: list[AudioMasterStemArtifact] = Field(default_factory=list)
    final_mix: AudioMasterStemArtifact | None = None
    timeline_fps: float = 24.0


class AudioMasterApplyResponse(BaseModel):
    ok: bool = True
    output_mode: AudioMasterOutputMode
    source_timeline_name: str = ""
    timeline_name: str = ""
    duplicated_timeline: bool = False
    replaced_clips: int = 0
    failed_clips: int = 0
    untouched_tracks: list[int] = Field(default_factory=list)
    placed_tracks: list[dict] = Field(default_factory=list)
    muted_source_tracks: list[int] = Field(default_factory=list)
    removed_previous: int = 0
