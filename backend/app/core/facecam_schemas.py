"""Pydantic schemas for Tab 10: Facecam Pro Enhancer (3D LUT Color Suite + Low-Light Polish)."""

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
    "resolve_color_page",  # Mode A: Native Resolve Color Page (Dynamic 33x33x33 .cube 3D LUT + optional .drx)
    "ffmpeg_lowlight",     # Mode B: Hardware VideoToolbox FFmpeg (hqdn3d + 3D LUT + CAS + vignette)
]

LightingClass = Literal[
    "daylight_balanced",
    "warm_indoor",
    "cool_dim",
    "low_light_noisy",
    "overexposed_flat",
]


class ColorWheelValues(BaseModel):
    """DaVinci Resolve-style 3-way color wheel offsets (RGB tint + master luma)."""

    r: float = Field(default=0.0, ge=-0.5, le=0.5)
    g: float = Field(default=0.0, ge=-0.5, le=0.5)
    b: float = Field(default=0.0, ge=-0.5, le=0.5)
    master: float = Field(default=0.0, ge=-0.5, le=0.5)


class HslBandAdjustment(BaseModel):
    """Single color-band Hue / Saturation / Luminance adjustment."""

    hue: float = Field(default=0.0, ge=-30.0, le=30.0)   # degrees shift
    sat: float = Field(default=0.0, ge=-0.5, le=0.5)     # relative saturation delta
    lum: float = Field(default=0.0, ge=-0.3, le=0.3)     # luminance delta


class HslAdjustments(BaseModel):
    """6-band HSL qualifier (Hue-vs-Hue, Hue-vs-Sat, Hue-vs-Lum)."""

    red: HslBandAdjustment = Field(default_factory=HslBandAdjustment)
    orange: HslBandAdjustment = Field(default_factory=HslBandAdjustment)  # primary skin-tone zone
    yellow: HslBandAdjustment = Field(default_factory=HslBandAdjustment)
    green: HslBandAdjustment = Field(default_factory=HslBandAdjustment)
    cyan: HslBandAdjustment = Field(default_factory=HslBandAdjustment)
    blue: HslBandAdjustment = Field(default_factory=HslBandAdjustment)


class ProColorGrade(BaseModel):
    """Full Color Page parameter set compiled into a 33x33x33 .cube 3D LUT."""

    # Exposure & White Balance
    exposure_ev: float = Field(default=0.0, ge=-2.0, le=2.0)
    temperature: float = Field(default=0.0, ge=-1.0, le=1.0)  # -1 cool/blue, +1 warm/amber
    tint: float = Field(default=0.0, ge=-1.0, le=1.0)         # -1 green, +1 magenta

    # 3-Way Primary Color Wheels (Lift / Gamma / Gain / Offset)
    lift: ColorWheelValues = Field(default_factory=ColorWheelValues)
    gamma: ColorWheelValues = Field(default_factory=ColorWheelValues)
    gain: ColorWheelValues = Field(default_factory=ColorWheelValues)
    offset: ColorWheelValues = Field(default_factory=ColorWheelValues)

    # Tone & Filmic Contrast
    contrast: float = Field(default=1.0, ge=0.5, le=1.6)
    pivot: float = Field(default=0.435, ge=0.15, le=0.85)
    highlights: float = Field(default=0.0, ge=-1.0, le=1.0)
    shadows: float = Field(default=0.0, ge=-1.0, le=1.0)
    whites: float = Field(default=0.0, ge=-0.5, le=0.5)
    blacks: float = Field(default=0.0, ge=-0.5, le=0.5)
    highlight_rolloff: float = Field(default=0.25, ge=0.0, le=1.0)

    # Color & Skin Protection
    saturation: float = Field(default=1.0, ge=0.0, le=2.0)
    vibrance: float = Field(default=0.0, ge=-0.6, le=0.8)
    skin_protect: float = Field(default=0.75, ge=0.0, le=1.0)

    # 6-Band HSL
    hsl: HslAdjustments = Field(default_factory=HslAdjustments)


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
    """User-adjustable fine-tuning sliders + optional Pro Color Page suite overrides."""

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

    # Pro 3D LUT Color Suite controls
    use_3d_lut: bool = True
    per_clip_auto: bool = False
    lut_size: int = Field(default=33, ge=17, le=33)
    pro_color: ProColorGrade | None = None


class LightingTelemetry(BaseModel):
    """Measured optical & skin-tone telemetry from sampled frames across the facecam range."""

    sample_count: int = Field(ge=1)
    luma_mean: float = Field(ge=0.0, le=1.0)
    luma_p5: float = Field(ge=0.0, le=1.0)
    luma_p95: float = Field(ge=0.0, le=1.0)
    dynamic_range_span: float = Field(ge=0.0, le=1.0)
    wb_shift_rg: float  # >0 means warm/red-heavy, <0 means cool/green-heavy
    wb_shift_bg: float  # >0 means cool/blue-heavy, <0 means warm/yellow-heavy
    sharpness_score: float = Field(ge=0.0)
    noise_floor_est: float = Field(ge=0.0)
    skin_pixel_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    skin_luma_mean: float = Field(default=0.5, ge=0.0, le=1.0)
    skin_sat_mean: float = Field(default=0.3, ge=0.0, le=1.0)
    skin_hue_deg: float = Field(default=24.0, ge=0.0, le=360.0)
    lighting_class: LightingClass
    recommended_mode: FacecamMode
    summary: str


class ComputedCdl(BaseModel):
    """ASC-CDL parameters applied as fallback or companion to Resolve Color Page Node 1."""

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


class FacecamCropRegion(BaseModel):
    """Normalized [0..1] crop region for FaceCam Pro analysis & preview (non-destructive to Resolve)."""

    x: float = Field(default=0.0, ge=0.0, le=0.95)
    y: float = Field(default=0.0, ge=0.0, le=0.95)
    w: float = Field(default=1.0, ge=0.05, le=1.0)
    h: float = Field(default=1.0, ge=0.05, le=1.0)

    def clamped(self) -> FacecamCropRegion:
        x = max(0.0, min(0.95, float(self.x)))
        y = max(0.0, min(0.95, float(self.y)))
        w = max(0.05, min(1.0 - x, float(self.w)))
        h = max(0.05, min(1.0 - y, float(self.h)))
        return FacecamCropRegion(
            x=round(x, 4),
            y=round(y, 4),
            w=round(w, 4),
            h=round(h, 4),
        )

    def is_full_frame(self) -> bool:
        c = self.clamped()
        return c.x <= 0.002 and c.y <= 0.002 and c.w >= 0.996 and c.h >= 0.996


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
    is_compound_clip: bool = False
    has_frame_mask: bool = False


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
    crop_region: FacecamCropRegion | None = None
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
    is_compound_source: bool = False
    detected_subject_box: FacecamCropRegion | None = None
    applied_crop_region: FacecamCropRegion | None = None
    telemetry: LightingTelemetry
    effective_mode: FacecamMode
    cdl: ComputedCdl
    pro_grade: ProColorGrade | None = None
    lut_path: str | None = None
    raw_preview_url: str
    enhanced_preview_url: str
    full_frame_preview_url: str | None = None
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
    crop_region: FacecamCropRegion | None = None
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
    is_compound_source: bool = False
    telemetry: LightingTelemetry
    cdl: ComputedCdl
    pro_grade: ProColorGrade | None = None
    lut_path: str | None = None
    lut_applied_clips: int = 0
    applied_clips: int = 0
    output_video_path: str | None = None
    drx_path_used: str | None = None
    bridge_result: dict | None = None
    message: str
