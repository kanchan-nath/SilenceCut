"""Pydantic schemas for Tab 5 (Voice Enhancer / Audacity Studio Suite) API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.voice_enhancer import EqBand, VoiceEnhanceSettings

VoicePresetId = Literal[
    "studio_5k_mic",
    "crisp_youtube",
    "warm_podcast",
    "phone_rescue",
    "eq_only_manual_noise",
    "custom",
]


class EqBandModel(BaseModel):
    freq_hz: float = Field(ge=30.0, le=18000.0)
    gain_db: float = Field(ge=-18.0, le=18.0)
    q: float = Field(default=1.4, ge=0.3, le=10.0)


class VoiceEnhanceSettingsModel(BaseModel):
    preset: VoicePresetId = "studio_5k_mic"

    # Repair & Cleanup (Audacity Clip Fix, Click Removal, Hum Notch)
    declip_enabled: bool = False
    declick_enabled: bool = False
    declick_threshold: float = Field(default=2.0, ge=1.0, le=10.0)
    hum_notch_hz: Literal[0, 50, 60] = 0

    # Noise reduction (toggle off for manual noise workflow)
    denoise_enabled: bool = True
    denoise_strength_db: float = Field(default=12.0, ge=0.0, le=25.0)
    denoise_floor_db: float = Field(default=-35.0, ge=-80.0, le=-20.0)
    noise_gate_enabled: bool = True
    noise_gate_threshold_db: float = Field(default=-44.0, ge=-65.0, le=-20.0)
    noise_gate_attack_ms: float = Field(default=10.0, ge=1.0, le=100.0)
    noise_gate_release_ms: float = Field(default=180.0, ge=20.0, le=800.0)
    noise_gate_range_db: float = Field(default=-18.4, ge=-60.0, le=-3.0)

    # Multi-band EQ & 10-Band Graphic EQ
    highpass_hz: float = Field(default=85.0, ge=0.0, le=250.0)
    lowpass_hz: float = Field(default=0.0, ge=0.0, le=20000.0)
    bass_gain_db: float = Field(default=3.5, ge=-12.0, le=12.0)
    mud_cut_db: float = Field(default=-3.5, ge=-12.0, le=6.0)
    mid_gain_db: float = Field(default=0.5, ge=-12.0, le=12.0)
    presence_gain_db: float = Field(default=3.5, ge=-12.0, le=12.0)
    treble_gain_db: float = Field(default=2.5, ge=-12.0, le=12.0)
    graphic_eq_10: dict[str, float] = Field(default_factory=dict)
    custom_bands: list[EqBandModel] = Field(default_factory=list)

    # Sibilance & Dynamics
    speech_leveler_enabled: bool = False
    speech_leveler_expansion: float = Field(default=4.0, ge=1.5, le=12.0)
    deesser_enabled: bool = True
    deesser_amount: float = Field(default=0.35, ge=0.0, le=1.0)
    compressor_enabled: bool = True
    compressor_threshold_db: float = Field(default=-20.0, ge=-45.0, le=-2.0)
    compressor_ratio: float = Field(default=3.0, ge=1.1, le=12.0)
    compressor_attack_ms: float = Field(default=12.0, ge=1.0, le=100.0)
    compressor_release_ms: float = Field(default=140.0, ge=20.0, le=600.0)
    compressor_knee_db: float = Field(default=4.0, ge=1.0, le=8.0)
    compressor_makeup_db: float = Field(default=2.0, ge=0.0, le=12.0)
    multiband_enabled: bool = False

    # Polish & Ambience
    studio_reverb_amount: float = Field(default=0.0, ge=0.0, le=0.40)
    fade_in_sec: float = Field(default=0.0, ge=0.0, le=5.0)
    fade_out_sec: float = Field(default=0.0, ge=0.0, le=5.0)

    # Loudness Normalization & Brickwall Limiter
    normalize_enabled: bool = True
    limiter_enabled: bool = True
    target_lufs: float = Field(default=-14.0, ge=-24.0, le=-8.0)
    true_peak_db: float = Field(default=-1.0, ge=-3.0, le=-0.1)

    def to_core(self) -> VoiceEnhanceSettings:
        return VoiceEnhanceSettings(
            preset=self.preset,
            declip_enabled=self.declip_enabled,
            declick_enabled=self.declick_enabled,
            declick_threshold=self.declick_threshold,
            hum_notch_hz=self.hum_notch_hz,
            denoise_enabled=self.denoise_enabled,
            denoise_strength_db=self.denoise_strength_db,
            denoise_floor_db=self.denoise_floor_db,
            noise_gate_enabled=self.noise_gate_enabled,
            noise_gate_threshold_db=self.noise_gate_threshold_db,
            noise_gate_attack_ms=self.noise_gate_attack_ms,
            noise_gate_release_ms=self.noise_gate_release_ms,
            noise_gate_range_db=self.noise_gate_range_db,
            highpass_hz=self.highpass_hz,
            lowpass_hz=self.lowpass_hz,
            bass_gain_db=self.bass_gain_db,
            mud_cut_db=self.mud_cut_db,
            mid_gain_db=self.mid_gain_db,
            presence_gain_db=self.presence_gain_db,
            treble_gain_db=self.treble_gain_db,
            graphic_eq_10={str(k): float(v) for k, v in self.graphic_eq_10.items()},
            custom_bands=[EqBand(freq_hz=b.freq_hz, gain_db=b.gain_db, q=b.q) for b in self.custom_bands],
            speech_leveler_enabled=self.speech_leveler_enabled,
            speech_leveler_expansion=self.speech_leveler_expansion,
            deesser_enabled=self.deesser_enabled,
            deesser_amount=self.deesser_amount,
            compressor_enabled=self.compressor_enabled,
            compressor_threshold_db=self.compressor_threshold_db,
            compressor_ratio=self.compressor_ratio,
            compressor_attack_ms=self.compressor_attack_ms,
            compressor_release_ms=self.compressor_release_ms,
            compressor_knee_db=self.compressor_knee_db,
            compressor_makeup_db=self.compressor_makeup_db,
            multiband_enabled=self.multiband_enabled,
            studio_reverb_amount=self.studio_reverb_amount,
            fade_in_sec=self.fade_in_sec,
            fade_out_sec=self.fade_out_sec,
            normalize_enabled=self.normalize_enabled,
            limiter_enabled=self.limiter_enabled,
            target_lufs=self.target_lufs,
            true_peak_db=self.true_peak_db,
        )


class AudioMetricsModel(BaseModel):
    duration_sec: float
    integrated_lufs: float
    rms_dbfs: float
    peak_dbfs: float
    noise_floor_dbfs: float
    sample_rate: int
    bit_depth: int


class VoiceDiagnosticProfileModel(BaseModel):
    duration_sec: float
    sample_rate: int
    fundamental_hz: float
    rms_dbfs: float
    peak_dbfs: float
    noise_floor_dbfs: float
    snr_db: float
    crest_factor_db: float
    clipped_sample_count: int
    click_spike_count: int
    detected_hum_hz: int
    hum_prominence_db: float
    mud_ratio_db: float
    nasal_ratio_db: float
    presence_ratio_db: float
    sibilance_ratio_db: float
    air_ratio_db: float
    summary: str


class VoicePresetInfo(BaseModel):
    id: str
    label: str
    description: str
    settings: VoiceEnhanceSettingsModel


class VoiceSourceResponse(BaseModel):
    job_id: str
    filename: str
    raw_wav_path: str
    metrics: AudioMetricsModel
    waveform_peaks: list[float]
    clip_count: int = 1
    source_audio_track: int | None = None
    audio_track_count: int | None = None
    has_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


class VoiceExtractRequest(BaseModel):
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    source_mode: Literal["resolve_timeline", "file"] = "resolve_timeline"
    file_path: str | None = None
    job_id: str | None = None
    source_audio_track: int = Field(default=1, ge=1, le=12)


class VoiceAutoProfileRequest(BaseModel):
    raw_wav_path: str
    base_preset: VoicePresetId = "studio_5k_mic"


class VoiceAutoProfileResponse(BaseModel):
    profile: VoiceDiagnosticProfileModel
    recommended_settings: VoiceEnhanceSettingsModel
    applied_fixes: list[str]


class VoiceProcessRequest(BaseModel):
    job_id: str
    raw_wav_path: str
    settings: VoiceEnhanceSettingsModel = Field(default_factory=VoiceEnhanceSettingsModel)
    auto_master: bool = False
    timeline_fps: float = Field(default=24.0, gt=0.0, le=120.0)
    timeline_start_frame: int = 0
    source_audio_track: int = Field(default=1, ge=1, le=12)
    track_index: int = Field(default=1, ge=1, le=12)
    bin_name: str = "SilenceCut_Voice"
    replace_existing: bool = True
    mute_original_track: bool = False
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    dispatch_to_resolve: bool = False


class VoiceProcessResponse(BaseModel):
    job_id: str
    output_wav_path: str
    duration_sec: float
    sample_rate: int
    bit_depth: int
    filter_chain: str
    before_metrics: AudioMetricsModel
    after_metrics: AudioMetricsModel
    before_peaks: list[float]
    after_peaks: list[float]
    resolve_payload: dict[str, Any]
    dispatched: bool = False
    bridge_result: dict[str, Any] | None = None
    auto_profile: VoiceDiagnosticProfileModel | None = None
    applied_fixes: list[str] = Field(default_factory=list)
