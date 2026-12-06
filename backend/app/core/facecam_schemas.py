"""Pydantic schemas for Tab 10: Facecam Pro Enhancer (Hybrid Color Page + Low-Light Polish)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FacecamPresetId = Literal[
    "crisp_studio",
    "warm_broadcast",
    "clean_daylight",
    "lowlight_rescue",
]

FacecamMode = Literal[
    "resolve_color_page",  # Mode A: Native Resolve Color Page (.drx PowerGrade + Auto-CDL)
    "ffmpeg_lowlight",     # Mode B: Hardware VideoToolbox FFmpeg (hqdn3d + adaptive color + CAS)
]

LightingClass = Literal[
    "daylight_balanced",
    "warm_indoor",
    "cool_dim",
    "low_light_noisy",
    "overexposed_flat",
]


class FacecamPresetInfo(BaseModel):
    preset_id: FacecamPresetId
    name: str
    tagline: str
    description: str
    default_sharpness: float = Field(ge=0.0, le=1.0)
    default_contrast: float = Field(ge=0.5, le=1.5)
    default_saturation: float = Field(ge=0.5, le=1.6)
    default_warmth: float = Field(ge=-0.3, le=0.3)
    default_vignette: float = Field(ge=0.0, le=1.0)
    default_denoise: float = Field(ge=0.0, le=1.0)
    drx_filename: str


class FacecamOverrides(BaseModel):
    """User-adjustable fine-tuning sliders layered on top of auto-lighting analysis."""

    preset_id: FacecamPresetId = "crisp_studio"
    mode: FacecamMode | Literal["auto"] = "auto"
    auto_lighting: bool = True
    exposure_bias: float = Field(default=0.0, ge=-0.35, le=0.35)
    warmth_bias: float = Field(default=0.0, ge=-0.25, le=0.25)
    contrast_boost: float = Field(default=1.08, ge=0.80, le=1.35)
    saturation_boost: float = Field(default=1.06, ge=0.70, le=1.45)
    sharpness: float = Field(default=0.45, ge=0.0, le=1.0)
    denoise: float = Field(default=0.35, ge=0.0, le=1.0)
    vignette: float = Field(default=0.22, ge=0.0, le=1.0)


class LightingTelemetry(BaseModel):
    """Measured optical telemetry from 5 sampled frames across the facecam range."""

    sample_count: int = Field(ge=1)
    luma_mean: float = Field(ge=0.0, le=1.0)
    luma_p5: float = Field(ge=0.0, le=1.0)
    luma_p95: float = Field(ge=0.0, le=1.0)
    dynamic_range_span: float = Field(ge=0.0, le=1.0)
    wb_shift_rg: float  # >0 means warm/red-heavy, <0 means cool/green-heavy
    wb_shift_bg: float  # >0 means cool/blue-heavy, <0 means warm/yellow-heavy
    sharpness_score: float = Field(ge=0.0)
    noise_floor_est: float = Field(ge=0.0)
    lighting_class: LightingClass
    recommended_mode: FacecamMode
    summary: str


class ComputedCdl(BaseModel):
    """ASC-CDL parameters applied to Resolve Color Page Node 1 via TimelineItem:SetCDL()."""

    node_index: int = 1
    slope: tuple[float, float, float] = (1.0, 1.0, 1.0)
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    power: tuple[float, float, float] = (1.0, 1.0, 1.0)
    saturation: float = 1.0

    def to_resolve_dict(self) -> dict[str, str]:
        return {
            "NodeIndex": str(self.node_index),
            "Slope": f"{self.slope[0]:.4f} {self.slope[1]:.4f} {self.slope[2]:.4f}",
            "Offset": f"{self.offset[0]:.4f} {self.offset[1]:.4f} {self.offset[2]:.4f}",
            "Power": f"{self.power[0]:.4f} {self.power[1]:.4f} {self.power[2]:.4f}",
            "Saturation": f"{self.saturation:.4f}",
        }


class FacecamClipInfo(BaseModel):
    clip_index: int
    name: str
    file_path: str
    tl_start: float
    tl_end: float
    duration_sec: float
    src_start_frame: float = 0.0
    src_end_frame: float = 0.0
    clip_fps: float = 24.0
    in_marked_range: bool = True


class FacecamContextResponse(BaseModel):
    connected: bool
    timeline_name: str = ""
    timeline_fps: float = 24.0
    timeline_start_frame: int = 0
    track_index: int = 1
    video_track_count: int = 1
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    clips: list[FacecamClipInfo] = Field(default_factory=list)


class FacecamAnalyzeRequest(BaseModel):
    source_mode: Literal["resolve_timeline", "file"] = "resolve_timeline"
    file_path: str | None = None
    track_index: int = Field(default=1, ge=1, le=16)
    use_mark_in_out: bool = True
    range_start_sec: float | None = None
    range_end_sec: float | None = None
    overrides: FacecamOverrides = Field(default_factory=FacecamOverrides)
    job_id: str | None = None


class FacecamAnalyzeResponse(BaseModel):
    job_id: str
    source_file_path: str
    range_start_sec: float
    range_end_sec: float
    duration_sec: float
    target_clip_indices: list[int] = Field(default_factory=list)
    total_track_clips: int = 0
    telemetry: LightingTelemetry
    effective_mode: FacecamMode
    cdl: ComputedCdl
    raw_preview_url: str
    enhanced_preview_url: str
    filter_chain_summary: str


class FacecamApplyRequest(BaseModel):
    job_id: str | None = None
    source_mode: Literal["resolve_timeline", "file"] = "resolve_timeline"
    file_path: str | None = None
    source_track_index: int = Field(default=1, ge=1, le=16)
    target_video_track: int = Field(default=2, ge=2, le=16)
    use_mark_in_out: bool = True
    apply_scope: Literal["entire_track", "marked_range"] = "entire_track"
    range_start_sec: float | None = None
    range_end_sec: float | None = None
    target_clip_indices: list[int] = Field(default_factory=list)
    overrides: FacecamOverrides = Field(default_factory=FacecamOverrides)
    backup_version_name: str = "SilenceCut_Original"
    grade_version_name: str = "SilenceCut_Facecam"
    bin_name: str = "SilenceCut_Facecam"
    replace_existing: bool = True
    timeline_fps: float = Field(default=24.0, gt=0)


class FacecamApplyResponse(BaseModel):
    job_id: str
    effective_mode: FacecamMode
    telemetry: LightingTelemetry
    cdl: ComputedCdl
    applied_clips: int = 0
    output_video_path: str | None = None
    drx_path_used: str | None = None
    bridge_result: dict | None = None
    message: str
