"""Pydantic schemas for Tab 5 (Voice Enhancer / Studio Mic Mastering) API."""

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

    # Noise reduction (toggle off for manual noise workflow)
    denoise_enabled: bool = True
    denoise_strength_db: float = Field(default=12.0, ge=0.0, le=25.0)
    denoise_floor_db: float = Field(default=-35.0, ge=-80.0, le=-20.0)
    noise_gate_enabled: bool = True
    noise_gate_threshold_db: float = Field(default=-44.0, ge=-65.0, le=-20.0)

    # Multi-band EQ
    highpass_hz: float = Field(default=85.0, ge=0.0, le=250.0)
    bass_gain_db: float = Field(default=3.5, ge=-12.0, le=12.0)
    mud_cut_db: float = Field(default=-3.5, ge=-12.0, le=6.0)
    mid_gain_db: float = Field(default=0.5, ge=-12.0, le=12.0)
    presence_gain_db: float = Field(default=3.5, ge=-12.0, le=12.0)
    treble_gain_db: float = Field(default=2.5, ge=-12.0, le=12.0)
    custom_bands: list[EqBandModel] = Field(default_factory=list)

    # Sibilance & Compression
    deesser_enabled: bool = True
    deesser_amount: float = Field(default=0.35, ge=0.0, le=1.0)
    compressor_enabled: bool = True
    compressor_threshold_db: float = Field(default=-20.0, ge=-45.0, le=-2.0)
    compressor_ratio: float = Field(default=3.0, ge=1.1, le=12.0)

    # Loudness Normalization
    normalize_enabled: bool = True
    target_lufs: float = Field(default=-14.0, ge=-24.0, le=-8.0)
    true_peak_db: float = Field(default=-1.0, ge=-3.0, le=-0.1)

    def to_core(self) -> VoiceEnhanceSettings:
        return VoiceEnhanceSettings(
            preset=self.preset,
            denoise_enabled=self.denoise_enabled,
            denoise_strength_db=self.denoise_strength_db,
            denoise_floor_db=self.denoise_floor_db,
            noise_gate_enabled=self.noise_gate_enabled,
            noise_gate_threshold_db=self.noise_gate_threshold_db,
            highpass_hz=self.highpass_hz,
            bass_gain_db=self.bass_gain_db,
            mud_cut_db=self.mud_cut_db,
            mid_gain_db=self.mid_gain_db,
            presence_gain_db=self.presence_gain_db,
            treble_gain_db=self.treble_gain_db,
            custom_bands=[EqBand(freq_hz=b.freq_hz, gain_db=b.gain_db, q=b.q) for b in self.custom_bands],
            deesser_enabled=self.deesser_enabled,
            deesser_amount=self.deesser_amount,
            compressor_enabled=self.compressor_enabled,
            compressor_threshold_db=self.compressor_threshold_db,
            compressor_ratio=self.compressor_ratio,
            normalize_enabled=self.normalize_enabled,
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


class VoiceExtractRequest(BaseModel):
    source_mode: Literal["resolve_timeline", "file"] = "resolve_timeline"
    file_path: str | None = None
    job_id: str | None = None
    source_audio_track: int = Field(default=1, ge=1, le=12)


class VoiceProcessRequest(BaseModel):
    job_id: str
    raw_wav_path: str
    settings: VoiceEnhanceSettingsModel = Field(default_factory=VoiceEnhanceSettingsModel)
    timeline_fps: float = Field(default=24.0, gt=0.0, le=120.0)
    timeline_start_frame: int = 0
    source_audio_track: int = Field(default=1, ge=1, le=12)
    track_index: int = Field(default=2, ge=1, le=12)
    bin_name: str = "SilenceCut_Voice"
    replace_existing: bool = True
    mute_original_track: bool = True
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
