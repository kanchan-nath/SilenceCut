"""Unit and integration tests for the SilenceCut Voice Enhancer (Studio Mic Mastering) engine."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

import pytest

from app.core.voice_enhancer import (
    VOICE_PRESETS,
    EqBand,
    TimelineAudioClip,
    VoiceEnhanceSettings,
    analyze_wav_metrics,
    assemble_timeline_voice_wav,
    build_voice_filter_chain,
    enhance_voice_audio,
    get_preset_settings,
)


def _write_synthetic_voice_wav(
    path: Path,
    *,
    duration_sec: float = 2.0,
    sample_rate: int = 48000,
    voice_amp: float = 0.08,
    noise_amp: float = 0.015,
    mud_amp: float = 0.05,
) -> Path:
    """Create a realistic synthetic voiceover WAV (speech burst + quiet noisy room tail)."""
    n_samples = int(duration_sec * sample_rate)
    frames = bytearray()
    # Deterministic lightweight LCG pseudo-random noise (no numpy needed)
    seed = 123456789
    for i in range(n_samples):
        t = i / sample_rate
        seed = (1103515245 * seed + 12345) & 0x7FFFFFFF
        white = ((seed / 0x7FFFFFFF) * 2.0 - 1.0) * noise_amp

        # Speak during 0.25s..1.45s, leave room noise elsewhere
        if 0.25 <= t <= 1.45:
            # Fundamental (~160 Hz) + muddy low-mid (320 Hz) + vocal formant (1200 Hz) + presence (3500 Hz)
            env = math.sin(math.pi * ((t - 0.25) / 1.20))
            speech = (
                voice_amp * math.sin(2.0 * math.pi * 160.0 * t)
                + mud_amp * math.sin(2.0 * math.pi * 320.0 * t)
                + (voice_amp * 0.5) * math.sin(2.0 * math.pi * 1200.0 * t)
                + (voice_amp * 0.25) * math.sin(2.0 * math.pi * 3500.0 * t)
            ) * env
            sample = speech + white
        else:
            # Pure background room hum (55 Hz) + hiss
            hum = (noise_amp * 0.8) * math.sin(2.0 * math.pi * 55.0 * t)
            sample = white + hum

        clamped = max(-0.99, min(0.99, sample))
        frames.extend(struct.pack("<h", int(clamped * 32767.0)))

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return path


def _band_energy_ratio(wav_path: Path, low_hz: float, high_hz: float) -> float:
    """Measure average signal power in [low_hz, high_hz] via DFT at target test frequencies."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())

    if sw == 2:
        total = len(raw) // 2
        vals = struct.unpack(f"<{total}h", raw)
        samples = [vals[i] / 32768.0 for i in range(0, total, ch)]
    elif sw == 3:
        # 24-bit signed little-endian PCM
        step = 3 * ch
        samples = []
        for idx in range(0, len(raw) - 2, step):
            b = raw[idx : idx + 3]
            val = int.from_bytes(b, byteorder="little", signed=True)
            samples.append(val / 8388608.0)
    else:
        raise ValueError(f"Unsupported sample width: {sw}")

    # Analyze a 0.25s slice inside the voiced region (0.5s..0.75s)
    start = int(0.5 * sr)
    end = min(len(samples), int(0.75 * sr))
    seg = samples[start:end]
    if not seg:
        return 0.0

    # Goertzel power at midpoint frequency
    target_hz = 0.5 * (low_hz + high_hz)
    n = len(seg)
    k = int(0.5 + (n * target_hz) / sr)
    omega = (2.0 * math.pi * k) / n
    coeff = 2.0 * math.cos(omega)
    s_prev = 0.0
    s_prev2 = 0.0
    for x in seg:
        s = x + coeff * s_prev - s_prev2
        s_prev2 = s_prev
        s_prev = s
    power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
    return max(0.0, power) / (n * n)


def test_presets_cover_studio_mic_and_manual_noise_modes():
    assert "studio_5k_mic" in VOICE_PRESETS
    assert "crisp_youtube" in VOICE_PRESETS
    assert "warm_podcast" in VOICE_PRESETS
    assert "phone_rescue" in VOICE_PRESETS
    assert "eq_only_manual_noise" in VOICE_PRESETS

    studio = get_preset_settings("studio_5k_mic")
    assert studio.denoise_enabled is True
    assert studio.bass_gain_db > 0
    assert studio.mud_cut_db < 0
    assert studio.presence_gain_db > 0
    assert studio.normalize_enabled is True
    assert studio.target_lufs == -14.0

    manual = get_preset_settings("eq_only_manual_noise")
    assert manual.denoise_enabled is False
    assert manual.noise_gate_enabled is False
    assert manual.normalize_enabled is True


def test_unknown_preset_raises_value_error():
    with pytest.raises(ValueError, match="Unknown voice preset"):
        get_preset_settings("nonexistent_preset")


def test_filter_chain_respects_manual_noise_bypass():
    settings = VoiceEnhanceSettings(
        denoise_enabled=False,
        noise_gate_enabled=False,
        highpass_hz=90.0,
        bass_gain_db=3.0,
        mud_cut_db=-3.5,
        presence_gain_db=4.0,
        treble_gain_db=-2.0,
        deesser_enabled=True,
        compressor_enabled=True,
    )
    chain = build_voice_filter_chain(settings)
    assert "afftdn" not in chain
    assert "agate" not in chain
    assert "highpass=f=90.0" in chain
    assert "bass=g=3.0" in chain
    assert "equalizer=f=320.0" in chain
    assert "equalizer=f=3500.0" in chain
    assert "treble=g=-2.0" in chain
    assert "deesser" in chain
    assert "acompressor" in chain


def test_filter_chain_includes_denoise_gate_and_custom_point_boosts():
    settings = VoiceEnhanceSettings(
        denoise_enabled=True,
        denoise_strength_db=14.0,
        noise_gate_enabled=True,
        noise_gate_threshold_db=-42.0,
        custom_bands=[
            EqBand(freq_hz=800.0, gain_db=-2.5, q=2.0),
            EqBand(freq_hz=6000.0, gain_db=3.0, q=1.5),
        ],
    )
    chain = build_voice_filter_chain(settings)
    assert "afftdn=nr=14.0" in chain
    assert "agate=" in chain
    assert "equalizer=f=800.0:t=q:w=2.0:g=-2.5" in chain
    assert "equalizer=f=6000.0:t=q:w=1.5:g=3.0" in chain


def test_enhance_voice_audio_normalizes_and_improves_quiet_noisy_mic(tmp_path: Path):
    src_wav = _write_synthetic_voice_wav(
        tmp_path / "macbook_raw.wav",
        duration_sec=2.0,
        voice_amp=0.06,
        noise_amp=0.015,
    )
    out_wav = tmp_path / "SilenceCut_Voice_Enhanced.wav"

    settings = get_preset_settings("studio_5k_mic")
    result = enhance_voice_audio(src_wav, out_wav, settings)

    assert out_wav.is_file()
    assert out_wav.stat().st_size > 10000
    assert result.sample_rate == 48000
    assert result.bit_depth == 24
    assert result.duration_sec == pytest.approx(2.0, abs=0.15)
    # Loudness normalization should lift quiet -30 dB mic closer to -14 LUFS target
    assert result.after_metrics.integrated_lufs > result.before_metrics.integrated_lufs + 5.0
    assert -17.5 <= result.after_metrics.integrated_lufs <= -11.5
    # Peak must never clip
    assert result.after_metrics.peak_dbfs <= -0.5
    # Waveform peaks generated for UI
    assert len(result.before_peaks) > 0
    assert len(result.after_peaks) > 0


def test_eq_treble_boost_vs_treble_cut_changes_high_frequency_energy(tmp_path: Path):
    src_wav = _write_synthetic_voice_wav(tmp_path / "eq_src.wav", duration_sec=1.5, voice_amp=0.15, noise_amp=0.002)

    boost_wav = tmp_path / "boost.wav"
    cut_wav = tmp_path / "cut.wav"

    boost_settings = VoiceEnhanceSettings(
        denoise_enabled=False,
        noise_gate_enabled=False,
        deesser_enabled=False,
        compressor_enabled=False,
        normalize_enabled=False,
        bass_gain_db=0.0,
        mud_cut_db=0.0,
        mid_gain_db=0.0,
        presence_gain_db=6.0,
        treble_gain_db=6.0,
    )
    cut_settings = VoiceEnhanceSettings(
        denoise_enabled=False,
        noise_gate_enabled=False,
        deesser_enabled=False,
        compressor_enabled=False,
        normalize_enabled=False,
        bass_gain_db=0.0,
        mud_cut_db=0.0,
        mid_gain_db=0.0,
        presence_gain_db=-6.0,
        treble_gain_db=-6.0,
    )

    enhance_voice_audio(src_wav, boost_wav, boost_settings)
    enhance_voice_audio(src_wav, cut_wav, cut_settings)

    boost_hi = _band_energy_ratio(boost_wav, 3400.0, 3600.0)
    cut_hi = _band_energy_ratio(cut_wav, 3400.0, 3600.0)
    assert boost_hi > cut_hi * 2.0


def test_manual_noise_mode_skips_denoiser_and_still_normalizes(tmp_path: Path):
    src_wav = _write_synthetic_voice_wav(tmp_path / "manual_src.wav", duration_sec=1.5, voice_amp=0.07)
    out_wav = tmp_path / "manual_out.wav"

    settings = get_preset_settings("eq_only_manual_noise")
    result = enhance_voice_audio(src_wav, out_wav, settings)

    assert "afftdn" not in result.filter_chain
    assert "agate" not in result.filter_chain
    assert out_wav.is_file()
    assert result.after_metrics.integrated_lufs > result.before_metrics.integrated_lufs


def test_missing_source_file_raises_file_not_found(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        enhance_voice_audio(tmp_path / "does_not_exist.wav", tmp_path / "out.wav", VoiceEnhanceSettings())


def test_analyze_wav_metrics_returns_valid_fields(tmp_path: Path):
    src_wav = _write_synthetic_voice_wav(tmp_path / "metrics.wav", duration_sec=1.2)
    metrics, peaks = analyze_wav_metrics(src_wav, num_bins=60)
    assert metrics.duration_sec == pytest.approx(1.2, abs=0.05)
    assert -60.0 <= metrics.rms_dbfs <= 0.0
    assert -60.0 <= metrics.peak_dbfs <= 0.0
    assert metrics.noise_floor_dbfs <= metrics.rms_dbfs + 1.0
    assert len(peaks) == 60


def test_assemble_timeline_voice_wav_stitches_multiple_clips_with_gaps_and_trims(tmp_path: Path):
    src_a = _write_synthetic_voice_wav(tmp_path / "clip_a.wav", duration_sec=2.0, voice_amp=0.15, noise_amp=0.001)
    src_b = _write_synthetic_voice_wav(tmp_path / "clip_b.wav", duration_sec=2.0, voice_amp=0.20, noise_amp=0.001)

    clips = [
        TimelineAudioClip(
            file_path=str(src_a),
            tl_start_sec=0.0,
            tl_end_sec=0.8,
            src_start_sec=0.3,
            src_duration_sec=0.8,
            name="Cut 1",
        ),
        TimelineAudioClip(
            file_path=str(src_a),
            tl_start_sec=0.8,
            tl_end_sec=1.6,
            src_start_sec=0.5,
            src_duration_sec=0.8,
            name="Cut 2",
        ),
        TimelineAudioClip(
            file_path=str(src_b),
            tl_start_sec=2.1,
            tl_end_sec=3.1,
            src_start_sec=0.4,
            src_duration_sec=1.0,
            name="VO Track 2 Clip 3",
        ),
    ]
    out_wav = tmp_path / "assembled_timeline.wav"
    assembled_path, count = assemble_timeline_voice_wav(clips, out_wav)

    assert assembled_path == out_wav
    assert count == 3
    assert out_wav.is_file()

    metrics, _ = analyze_wav_metrics(out_wav)
    assert metrics.sample_rate == 48000
    assert metrics.duration_sec == pytest.approx(3.1, abs=0.05)

    # Verify the 0.5s gap (1.65s..2.05s) is pure silence while clip 3 (2.3s..2.8s) has audio
    with wave.open(str(out_wav), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    vals = struct.unpack(f"<{len(raw) // 2}h", raw)
    gap_slice = vals[int(1.65 * sr) : int(2.05 * sr)]
    clip3_slice = vals[int(2.3 * sr) : int(2.8 * sr)]
    assert max(abs(v) for v in gap_slice) == 0
    assert max(abs(v) for v in clip3_slice) > 1000


def test_assemble_timeline_voice_wav_empty_raises_value_error(tmp_path: Path):
    with pytest.raises(ValueError, match="No valid audio clips"):
        assemble_timeline_voice_wav([], tmp_path / "empty.wav")

