"""Automatic acoustic & spectral voice profiler for SilenceCut Voice Clean Studio Suite.

Inspects any 48 kHz voiceover WAV in ~200-400 ms using NumPy + SciPy Welch PSD & time-domain
heuristics to detect:
- Fundamental vocal pitch (F0) & warmth range
- 50 Hz / 60 Hz power-line hum (mains + harmonics)
- Digital clipping / distortion count
- Mouth clicks / transient pop spikes
- Room noise floor & SNR
- Spectral balance: muddiness (200-400 Hz), nasal honk (800-1500 Hz),
  presence (2.5-5 kHz), sibilance (5.5-9 kHz), and high-frequency air (9-15 kHz)
- Dynamic range / crest factor (determines Speech Auto-Leveler, Compressor & Multiband tuning)

Produces a tailored VoiceEnhanceSettings configuration + human-readable explanation list.
"""

from __future__ import annotations

import math
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import signal

from app.core.voice_enhancer import VoiceEnhanceSettings, get_preset_settings


@dataclass(frozen=True)
class VoiceDiagnosticProfile:
    """Structured acoustic & spectral diagnosis of a voiceover recording."""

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
    detected_hum_hz: int  # 0, 50, or 60
    hum_prominence_db: float
    mud_ratio_db: float  # 200-400 Hz vs 500-2000 Hz reference
    nasal_ratio_db: float  # 850-1500 Hz vs reference
    presence_ratio_db: float  # 2500-5000 Hz vs reference
    sibilance_ratio_db: float  # 5500-9000 Hz vs reference
    air_ratio_db: float  # 9000-15000 Hz vs reference
    summary: str


def _clamp(val: float, lo: float, hi: float) -> float:
    return float(max(lo, min(hi, val)))


def _read_wav_numpy_mono(wav_path: Path, max_seconds: float = 90.0) -> tuple[np.ndarray, int]:
    """Read 16-bit or 24-bit WAV into float32 mono array in [-1, 1] (capped for M2 speed)."""
    with wave.open(str(wav_path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        sw = wf.getsampwidth()
        total_frames = wf.getnframes()
        read_frames = min(total_frames, int(sr * max_seconds))
        raw = wf.readframes(read_frames)

    if read_frames == 0 or not raw:
        return np.zeros(0, dtype=np.float32), sr

    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        # Sign-extend 24-bit little-endian to int32
        u32 = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        u32 = np.where(u32 >= 0x800000, u32 - 0x1000000, u32)
        arr = u32.astype(np.float32) / 8388608.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sw * 8}-bit")

    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return arr, sr


def _estimate_f0_hz(voiced_samples: np.ndarray, sr: int) -> float:
    """Estimate median human vocal fundamental pitch F0 (75..320 Hz) via FFT autocorrelation."""
    if len(voiced_samples) < int(sr * 0.08):
        return 145.0
    frame_len = int(sr * 0.04)  # 40 ms
    hop = frame_len
    min_lag = max(1, int(sr / 320.0))
    max_lag = min(frame_len - 1, int(sr / 75.0))
    if max_lag <= min_lag:
        return 145.0

    # Sample up to 30 voiced frames evenly
    max_starts = max(1, (len(voiced_samples) - frame_len) // hop)
    step = max(1, max_starts // 30)
    f0s: list[float] = []
    window = np.hanning(frame_len).astype(np.float32)

    for idx in range(0, max_starts, step):
        seg = voiced_samples[idx * hop : idx * hop + frame_len]
        if len(seg) < frame_len:
            break
        rms = float(np.sqrt(np.mean(seg * seg)))
        if rms < 0.01:
            continue
        x = (seg - np.mean(seg)) * window
        spec = np.fft.rfft(x, n=frame_len * 2)
        acf = np.fft.irfft(spec * np.conj(spec))[:frame_len]
        if acf[0] <= 1e-9:
            continue
        norm_acf = acf[min_lag:max_lag] / acf[0]
        peak_idx = int(np.argmax(norm_acf))
        if norm_acf[peak_idx] >= 0.35:
            lag = min_lag + peak_idx
            f0s.append(float(sr) / float(lag))

    if not f0s:
        return 145.0
    return float(np.median(f0s))


def _band_power_db(freqs: np.ndarray, psd: np.ndarray, lo: float, hi: float) -> float:
    mask = (freqs >= lo) & (freqs <= hi)
    if not np.any(mask):
        return -90.0
    mean_p = float(np.mean(psd[mask]))
    if mean_p <= 1e-18:
        return -90.0
    return float(10.0 * math.log10(mean_p))


def profile_voice_wav(wav_path: str | Path) -> VoiceDiagnosticProfile:
    """Analyze a voiceover WAV and return a full acoustic & spectral diagnostic profile."""
    path = Path(wav_path)
    if not path.is_file():
        raise FileNotFoundError(f"WAV file not found: {path}")

    samples, sr = _read_wav_numpy_mono(path)
    n = len(samples)
    duration_sec = n / float(sr) if sr > 0 else 0.0
    if n < 512:
        return VoiceDiagnosticProfile(
            duration_sec=round(duration_sec, 3),
            sample_rate=sr,
            fundamental_hz=145.0,
            rms_dbfs=-60.0,
            peak_dbfs=-60.0,
            noise_floor_dbfs=-70.0,
            snr_db=10.0,
            crest_factor_db=10.0,
            clipped_sample_count=0,
            click_spike_count=0,
            detected_hum_hz=0,
            hum_prominence_db=0.0,
            mud_ratio_db=0.0,
            nasal_ratio_db=0.0,
            presence_ratio_db=0.0,
            sibilance_ratio_db=0.0,
            air_ratio_db=0.0,
            summary="Clip too short for full spectral profiling; using studio defaults.",
        )

    abs_s = np.abs(samples)
    peak = float(np.max(abs_s))
    rms = float(np.sqrt(np.mean(samples * samples)))
    peak_dbfs = 20.0 * math.log10(max(peak, 1e-9))
    rms_dbfs = 20.0 * math.log10(max(rms, 1e-9))

    # 1. Clipping detection (samples >= 0.975 / -0.22 dBFS)
    clipped_count = int(np.count_nonzero(abs_s >= 0.975))

    # 2. Frame-wise RMS (50 ms) to separate voiced speech vs background room floor
    frame_len = max(1, int(sr * 0.05))
    n_frames = n // frame_len
    trimmed = samples[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    frame_db = 20.0 * np.log10(np.maximum(frame_rms, 1e-9))

    noise_floor_dbfs = float(np.percentile(frame_db, 15))
    speech_level_dbfs = float(np.percentile(frame_db, 85))
    snr_db = max(0.0, speech_level_dbfs - noise_floor_dbfs)
    crest_factor_db = max(0.0, peak_dbfs - speech_level_dbfs)

    # Extract voiced frames for spectral & pitch analysis
    voiced_thresh = max(noise_floor_dbfs + 6.0, speech_level_dbfs - 16.0)
    voiced_mask = frame_db >= voiced_thresh
    if np.count_nonzero(voiced_mask) >= 3:
        voiced_samples = trimmed[voiced_mask].ravel()
    else:
        voiced_samples = samples

    # 3. Mouth click / impulsive pop detection via high-pass first-difference transient spikes
    diff = np.abs(np.diff(samples))
    diff_med = float(np.median(diff)) + 1e-6
    # Count isolated extreme transient spikes (> 18x median diff and > 0.12 amplitude)
    click_mask = (diff > max(0.12, diff_med * 18.0))
    # Debounce clicks within 5 ms windows
    click_indices = np.flatnonzero(click_mask)
    click_count = 0
    if len(click_indices) > 0:
        min_gap = int(sr * 0.005)
        last_idx = -min_gap * 2
        for ci in click_indices:
            if int(ci) - last_idx >= min_gap:
                click_count += 1
                last_idx = int(ci)

    # 4. Power-line hum detection (50 Hz vs 60 Hz) via high-res Welch PSD on full signal
    nperseg_hum = min(len(samples), 16384)
    freqs_h, psd_h = signal.welch(samples, fs=sr, nperseg=nperseg_hum)

    def _hum_prominence(base_hz: float) -> float:
        tone = _band_power_db(freqs_h, psd_h, base_hz - 2.5, base_hz + 2.5)
        left = _band_power_db(freqs_h, psd_h, base_hz - 14.0, base_hz - 5.0)
        right = _band_power_db(freqs_h, psd_h, base_hz + 5.0, base_hz + 14.0)
        return tone - 0.5 * (left + right)

    prom_50 = _hum_prominence(50.0)
    prom_60 = _hum_prominence(60.0)
    detected_hum_hz = 0
    hum_prominence_db = max(prom_50, prom_60)
    if prom_50 >= 9.0 and prom_50 >= prom_60:
        detected_hum_hz = 50
        hum_prominence_db = prom_50
    elif prom_60 >= 9.0 and prom_60 > prom_50:
        detected_hum_hz = 60
        hum_prominence_db = prom_60

    # 5. Voiced spectral balance via Welch PSD
    nperseg_v = min(len(voiced_samples), 4096)
    freqs_v, psd_v = signal.welch(voiced_samples, fs=sr, nperseg=nperseg_v)

    ref_db = _band_power_db(freqs_v, psd_v, 500.0, 2000.0)
    mud_db = _band_power_db(freqs_v, psd_v, 200.0, 400.0) - ref_db
    nasal_db = _band_power_db(freqs_v, psd_v, 850.0, 1500.0) - ref_db
    presence_db = _band_power_db(freqs_v, psd_v, 2500.0, 5000.0) - ref_db
    sibilance_db = _band_power_db(freqs_v, psd_v, 5500.0, 9000.0) - ref_db
    air_db = _band_power_db(freqs_v, psd_v, 9000.0, 15000.0) - ref_db

    # 6. Vocal fundamental F0
    f0_hz = _estimate_f0_hz(voiced_samples, sr)

    notes: list[str] = []
    if detected_hum_hz:
        notes.append(f"{detected_hum_hz} Hz power hum (+{hum_prominence_db:.1f} dB)")
    if clipped_count >= 12:
        notes.append(f"clipping ({clipped_count} samples)")
    if click_count >= 4:
        notes.append(f"mouth clicks/pops ({click_count} spikes)")
    if noise_floor_dbfs > -42.0:
        notes.append(f"elevated room noise ({noise_floor_dbfs:.1f} dBFS)")
    if mud_db > 4.0:
        notes.append("boxy low-mid mud")
    if sibilance_db > -6.0:
        notes.append("sharp sibilance (5.5–9 kHz)")
    if presence_db < -14.0:
        notes.append("dull vocal presence")

    summary = (
        f"Voice F0 ~{f0_hz:.0f} Hz · SNR {snr_db:.1f} dB · Noise {noise_floor_dbfs:.1f} dBFS"
        + (f" · Detected: {', '.join(notes)}." if notes else " · Clean baseline ready for studio polish.")
    )

    return VoiceDiagnosticProfile(
        duration_sec=round(duration_sec, 3),
        sample_rate=sr,
        fundamental_hz=round(f0_hz, 1),
        rms_dbfs=round(rms_dbfs, 2),
        peak_dbfs=round(peak_dbfs, 2),
        noise_floor_dbfs=round(noise_floor_dbfs, 2),
        snr_db=round(snr_db, 2),
        crest_factor_db=round(crest_factor_db, 2),
        clipped_sample_count=clipped_count,
        click_spike_count=click_count,
        detected_hum_hz=detected_hum_hz,
        hum_prominence_db=round(hum_prominence_db, 2),
        mud_ratio_db=round(mud_db, 2),
        nasal_ratio_db=round(nasal_db, 2),
        presence_ratio_db=round(presence_db, 2),
        sibilance_ratio_db=round(sibilance_db, 2),
        air_ratio_db=round(air_db, 2),
        summary=summary,
    )


def compute_auto_voice_settings(
    profile: VoiceDiagnosticProfile,
    base_preset: str = "studio_5k_mic",
) -> tuple[VoiceEnhanceSettings, list[str]]:
    """Convert an acoustic VoiceDiagnosticProfile into tailored Audacity-class DSP settings."""
    try:
        s = get_preset_settings(base_preset)
    except ValueError:
        s = get_preset_settings("studio_5k_mic")

    s.preset = "custom"
    fixes: list[str] = []

    # 1. Clip Fix
    if profile.clipped_sample_count >= 12 or profile.peak_dbfs >= -0.25:
        s.declip_enabled = True
        fixes.append(f"Enabled Clip Fix (adeclip) for {profile.clipped_sample_count} clipped samples.")
    else:
        s.declip_enabled = False

    # 2. Mouth Click / Plosive Removal
    if profile.click_spike_count >= 4:
        s.declick_enabled = True
        s.declick_threshold = 2.0 if profile.click_spike_count >= 12 else 2.6
        fixes.append(f"Enabled Click/Pop Removal (adeclick) for {profile.click_spike_count} transient spikes.")
    else:
        s.declick_enabled = False

    # 3. 50 Hz / 60 Hz Power-Line Hum Notch
    if profile.detected_hum_hz in (50, 60):
        s.hum_notch_hz = profile.detected_hum_hz
        fixes.append(
            f"Added surgical {profile.detected_hum_hz} Hz hum notch (+2nd/3rd harmonics) "
            f"for +{profile.hum_prominence_db:.1f} dB mains hum."
        )
    else:
        s.hum_notch_hz = 0

    # 4. Pitch-locked High-Pass Rumble Cut (keeps fundamental vocal warmth intact)
    hp = _clamp(profile.fundamental_hz * 0.62, 65.0, 115.0)
    s.highpass_hz = round(hp / 5.0) * 5.0
    fixes.append(f"Set High-Pass rumble cut to {s.highpass_hz:.0f} Hz (locked below your ~{profile.fundamental_hz:.0f} Hz F0).")

    # 5. Adaptive Spectral Noise Reduction & Noise Gate
    if profile.noise_floor_dbfs > -52.0:
        s.denoise_enabled = True
        if profile.noise_floor_dbfs > -34.0:
            s.denoise_strength_db = 16.0
        elif profile.noise_floor_dbfs > -42.0:
            s.denoise_strength_db = 12.0
        else:
            s.denoise_strength_db = 8.0
        s.denoise_floor_db = round(_clamp(profile.noise_floor_dbfs + 3.0, -65.0, -22.0), 1)
        s.noise_gate_enabled = True
        s.noise_gate_threshold_db = round(_clamp(profile.noise_floor_dbfs + 5.0, -58.0, -28.0), 1)
        fixes.append(
            f"Calibrated FFT Denoise ({s.denoise_strength_db:.0f} dB @ floor {s.denoise_floor_db:.0f} dB) "
            f"& Gate ({s.noise_gate_threshold_db:.0f} dB) to room floor ({profile.noise_floor_dbfs:.1f} dBFS)."
        )
    else:
        s.denoise_enabled = True
        s.denoise_strength_db = 5.0
        s.denoise_floor_db = -55.0
        s.noise_gate_enabled = False
        fixes.append(f"Low room noise ({profile.noise_floor_dbfs:.1f} dBFS): applied light 5 dB denoise, gate bypassed.")

    # 6. Spectral EQ & 10-Band Graphic EQ Auto-Tuning
    geq: dict[str, float] = {str(f): 0.0 for f in (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)}

    # Mud cut (200-400 Hz)
    if profile.mud_ratio_db > 4.5:
        s.mud_cut_db = round(_clamp(-(profile.mud_ratio_db - 2.0) * 0.55, -6.0, -2.5), 1)
        geq["250"] = round(_clamp(s.mud_cut_db * 0.35, -3.0, 0.0), 1)
        fixes.append(f"Cut boxy 250–320 Hz mud ({s.mud_cut_db:.1f} dB) to clean bedroom resonance.")
    elif profile.mud_ratio_db < -2.0:
        s.mud_cut_db = -1.0
        s.bass_gain_db = round(_clamp(s.bass_gain_db + 1.0, 1.5, 5.5), 1)
        geq["125"] = 1.5
        fixes.append("Added gentle 125–130 Hz chest warmth for thin mic response.")

    # Nasal resonance (850-1500 Hz)
    if profile.nasal_ratio_db > 3.5:
        geq["1000"] = round(_clamp(-(profile.nasal_ratio_db - 2.0) * 0.45, -3.5, -1.0), 1)
        fixes.append(f"Tamed nasal 1 kHz peak ({geq['1000']:.1f} dB).")

    # Presence / vocal clarity (2.5-5 kHz)
    if profile.presence_ratio_db < -14.0:
        s.presence_gain_db = 4.5
        geq["4000"] = 1.5
        fixes.append("Boosted 3.5–4 kHz vocal clarity (+4.5 dB) for crisp articulation.")
    elif profile.presence_ratio_db > -5.0:
        s.presence_gain_db = 1.5

    # Air / high-frequency hiss (9-15 kHz)
    if profile.air_ratio_db < -24.0:
        s.treble_gain_db = 3.0
        geq["8000"] = 1.5
        geq["16000"] = 1.0
    elif profile.air_ratio_db > -10.0:
        s.treble_gain_db = -1.5
        s.lowpass_hz = 16000.0
        fixes.append("Rolled off harsh high-frequency mic hiss above 16 kHz.")

    s.graphic_eq_10 = geq

    # 7. Sibilance / De-Esser Auto-Tuning
    if profile.sibilance_ratio_db > -7.0:
        s.deesser_enabled = True
        s.deesser_amount = round(_clamp(0.45 + (profile.sibilance_ratio_db + 7.0) * 0.04, 0.45, 0.78), 2)
        fixes.append(f"Increased De-Esser to {int(s.deesser_amount * 100)}% to smooth sharp 'S'/'SH' sibilance.")
    else:
        s.deesser_enabled = True
        s.deesser_amount = 0.30

    # 8. Dynamics: Speech Auto-Leveler, Compressor & 3-Band Multiband
    if profile.crest_factor_db > 13.0 or profile.rms_dbfs < -24.0:
        s.speech_leveler_enabled = True
        s.speech_leveler_expansion = 4.5
        s.compressor_enabled = True
        s.compressor_threshold_db = round(_clamp(profile.rms_dbfs + 4.0, -28.0, -14.0), 1)
        s.compressor_ratio = 3.5
        s.multiband_enabled = True
        fixes.append(
            f"Enabled Speech Auto-Leveler + 3-Band Multiband Compressor for wide dynamic range "
            f"(crest {profile.crest_factor_db:.1f} dB)."
        )
    else:
        s.speech_leveler_enabled = False
        s.compressor_enabled = True
        s.compressor_threshold_db = round(_clamp(profile.rms_dbfs + 5.0, -26.0, -14.0), 1)
        s.compressor_ratio = 2.8
        s.multiband_enabled = False

    # 9. Broadcast Loudness & Brickwall Limiter
    s.normalize_enabled = True
    s.limiter_enabled = True
    s.target_lufs = -14.0 if base_preset != "warm_podcast" else -16.0
    s.true_peak_db = -1.0
    fixes.append(f"Locked Two-Pass EBU R128 loudness to {s.target_lufs:.1f} LUFS with -1.0 dBTP brickwall limiter.")

    return s, fixes
