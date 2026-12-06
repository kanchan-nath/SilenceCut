"""Physically-modeled one-way pen/marker-on-paper scratch audio synthesizer (48 kHz stereo PCM WAV).

Pure NumPy + stdlib wave — zero external audio dependencies, ultra-fast on Apple Silicon M2.
Produces a single, continuous, unimodal (low -> high -> low) friction sweep locked to
`draw_duration_sec`, with velocity-linked brightness so the pen naturally swells in the
middle of the stroke and tapers smoothly at touchdown and lift-off — never repeating or double-humped.
"""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np

AUDIO_SAMPLE_RATE = 48000


def _fft_bandpass(signal: np.ndarray, sr: int, low_hz: float, high_hz: float) -> np.ndarray:
    """Zero-phase FFT bandpass filter with smooth cosine roll-off."""
    n = signal.size
    if n == 0:
        return signal
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    spec = np.fft.rfft(signal)

    low_width = max(40.0, low_hz * 0.28)
    high_width = max(220.0, (high_hz - low_hz) * 0.22)

    low_gain = np.clip((freqs - (low_hz - low_width)) / low_width, 0.0, 1.0)
    low_gain = 0.5 - 0.5 * np.cos(math.pi * low_gain)

    high_gain = np.clip(((high_hz + high_width) - freqs) / high_width, 0.0, 1.0)
    high_gain = 0.5 - 0.5 * np.cos(math.pi * high_gain)

    filtered = np.fft.irfft(spec * (low_gain * high_gain), n=n)
    return filtered.astype(np.float32)


def _fft_lowpass(signal: np.ndarray, sr: int, cutoff_hz: float) -> np.ndarray:
    """Zero-phase FFT lowpass filter for smooth aperiodic paper-fiber texture."""
    n = signal.size
    if n == 0:
        return signal
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    spec = np.fft.rfft(signal)
    width = max(5.0, cutoff_hz * 0.5)
    gain = np.clip(((cutoff_hz + width) - freqs) / width, 0.0, 1.0)
    gain = 0.5 - 0.5 * np.cos(math.pi * gain)
    return np.fft.irfft(spec * gain, n=n).astype(np.float32)


def synthesize_scratch_samples(
    *,
    scratch_sound: str,
    draw_duration_sec: float,
    total_duration_sec: float,
    volume_db: float = -8.0,
    style: str = "double_ellipse",
    seed: int = 42,
    sample_rate: int = AUDIO_SAMPLE_RATE,
) -> np.ndarray:
    """Synthesize a stereo float32 [-1, 1] one-way (low -> high -> low) pen-on-paper scratch."""
    total_dur = max(float(total_duration_sec), float(draw_duration_sec), 0.3)
    draw_dur = min(max(float(draw_duration_sec), 0.15), total_dur)
    total_samples = max(1, int(round(total_dur * sample_rate)))

    if scratch_sound == "none":
        return np.zeros((total_samples, 2), dtype=np.float32)

    draw_samples = max(1, int(round(draw_dur * sample_rate)))
    rng = np.random.default_rng(int(seed) + 2026)
    progress = np.linspace(0.0, 1.0, draw_samples, endpoint=False, dtype=np.float32)

    # Single continuous one-way velocity arch: starts softly at 0 (pen touchdown),
    # swells smoothly to peak speed in the middle (~0.48), and glides back down to 0 (lift-off).
    # Strictly unimodal — zero double-humps, zero mid-stroke dips, zero repetition.
    arch = np.sin(math.pi * progress)
    # Asymmetric slightly-earlier peak (natural hand flick) while remaining 100% smooth
    vel_arch = (arch ** 1.15) * (0.94 + 0.06 * np.cos(math.pi * progress))
    vel_arch = np.clip(vel_arch, 0.0, 1.0).astype(np.float32)

    # Velocity-linked brightness curve: high frequencies bloom only when pen speed is high
    bright_curve = (arch ** 1.85).astype(np.float32)

    # Organic aperiodic paper-fiber texture (bandlimited random envelope, NOT periodic sine LFO)
    raw_tex = rng.standard_normal(draw_samples).astype(np.float32)
    tex_cutoff = 28.0 if scratch_sound == "felt_marker" else (48.0 if scratch_sound == "ballpoint_pen" else 38.0)
    smooth_tex = _fft_lowpass(raw_tex, sample_rate, tex_cutoff)
    tex_std = float(np.std(smooth_tex)) or 1.0
    fiber_mod = np.clip(1.0 + 0.14 * (smooth_tex / tex_std), 0.72, 1.28).astype(np.float32)

    # Correlated stereo broadband noise (~80% center, ~20% natural paper room width)
    mono_core = rng.standard_normal(draw_samples).astype(np.float32)
    noise_l = 0.82 * mono_core + 0.18 * rng.standard_normal(draw_samples).astype(np.float32)
    noise_r = 0.82 * mono_core + 0.18 * rng.standard_normal(draw_samples).astype(np.float32)

    if scratch_sound == "felt_marker":
        # Warm fibrous marker-on-paper sweep:
        # Low-mid body carries the gentle start/end; high-mid felt friction swells in the fast middle
        low_l = _fft_bandpass(noise_l, sample_rate, 500.0, 2100.0) * 0.55
        low_r = _fft_bandpass(noise_r, sample_rate, 500.0, 2100.0) * 0.55
        mid_l = _fft_bandpass(noise_l, sample_rate, 1900.0, 5400.0) * 0.95
        mid_r = _fft_bandpass(noise_r, sample_rate, 1900.0, 5400.0) * 0.95
        air_l = _fft_bandpass(noise_l, sample_rate, 5000.0, 9200.0) * 0.35
        air_r = _fft_bandpass(noise_r, sample_rate, 5000.0, 9200.0) * 0.35

        sig_l = (low_l * vel_arch + (mid_l + air_l) * bright_curve) * fiber_mod
        sig_r = (low_r * vel_arch + (mid_r + air_r) * bright_curve) * fiber_mod

    elif scratch_sound == "ballpoint_pen":
        # Crisp, focused nib-on-paper scratch that glides cleanly from soft -> sharp -> soft
        low_l = _fft_bandpass(noise_l, sample_rate, 1400.0, 3800.0) * 0.50
        low_r = _fft_bandpass(noise_r, sample_rate, 1400.0, 3800.0) * 0.50
        crisp_l = _fft_bandpass(noise_l, sample_rate, 3800.0, 10800.0) * 1.00
        crisp_r = _fft_bandpass(noise_r, sample_rate, 3800.0, 10800.0) * 1.00

        # Subtle micro paper-tooth texture scaled by velocity
        impulses = (rng.random(draw_samples) > 0.994).astype(np.float32) * rng.uniform(0.25, 0.85, draw_samples)
        impulses = _fft_bandpass(impulses, sample_rate, 3200.0, 9500.0) * 0.38
        sig_l = (low_l * vel_arch + (crisp_l + impulses) * bright_curve) * fiber_mod
        sig_r = (low_r * vel_arch + (crisp_r + impulses) * bright_curve) * fiber_mod

    else:  # chalk_pencil
        # Dry graphite/chalk stroke: textured mid-range scrape with smooth one-way swell
        grit_l = _fft_bandpass(noise_l, sample_rate, 750.0, 2900.0) * 0.80
        grit_r = _fft_bandpass(noise_r, sample_rate, 750.0, 2900.0) * 0.80
        scrape_l = _fft_bandpass(noise_l, sample_rate, 2800.0, 7400.0) * 0.85
        scrape_r = _fft_bandpass(noise_r, sample_rate, 2800.0, 7400.0) * 0.85

        sig_l = (grit_l * vel_arch + scrape_l * bright_curve) * fiber_mod
        sig_r = (grit_r * vel_arch + scrape_r * bright_curve) * fiber_mod

    # Guarantee zero clicks at sample 0 and final sample
    edge_n = min(draw_samples // 10, max(1, int(round(0.012 * sample_rate))))
    sig_l[:edge_n] *= np.linspace(0.0, 1.0, edge_n, dtype=np.float32)
    sig_r[:edge_n] *= np.linspace(0.0, 1.0, edge_n, dtype=np.float32)
    sig_l[-edge_n:] *= np.linspace(1.0, 0.0, edge_n, dtype=np.float32)
    sig_r[-edge_n:] *= np.linspace(1.0, 0.0, edge_n, dtype=np.float32)

    # Normalize peak to 0.92 then apply requested dB level
    peak = max(float(np.max(np.abs(sig_l))), float(np.max(np.abs(sig_r))), 1e-6)
    linear_gain = (0.92 / peak) * (10.0 ** (float(volume_db) / 20.0))
    sig_l = np.clip(sig_l * linear_gain, -0.98, 0.98)
    sig_r = np.clip(sig_r * linear_gain, -0.98, 0.98)

    stereo = np.zeros((total_samples, 2), dtype=np.float32)
    stereo[:draw_samples, 0] = sig_l
    stereo[:draw_samples, 1] = sig_r
    return stereo


def write_scratch_wav(
    out_wav_path: str | Path,
    *,
    scratch_sound: str,
    draw_duration_sec: float,
    total_duration_sec: float,
    volume_db: float = -8.0,
    style: str = "double_ellipse",
    seed: int = 42,
    sample_rate: int = AUDIO_SAMPLE_RATE,
) -> Path:
    """Synthesize and save a 48 kHz 16-bit stereo PCM WAV scratch clip."""
    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    stereo = synthesize_scratch_samples(
        scratch_sound=scratch_sound,
        draw_duration_sec=draw_duration_sec,
        total_duration_sec=total_duration_sec,
        volume_db=volume_db,
        style=style,
        seed=seed,
        sample_rate=sample_rate,
    )
    pcm16 = (np.clip(stereo, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return out_path
