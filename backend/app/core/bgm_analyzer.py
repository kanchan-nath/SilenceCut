"""Pure NumPy + FFmpeg BGM analyzer: BPM, beat grid, bars, RMS energy, and peak/non-peak sections."""

from __future__ import annotations

import math
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core.bgm_schemas import BgmSection, BgmSectionKind
from app.core.ffmpeg_io import resolve_ffmpeg_bin

BGM_SAMPLE_RATE = 48000
ANALYSIS_HOP_SEC = 0.25


@dataclass
class BgmAnalysisResult:
    """In-memory musical structure extracted from a BGM track."""

    duration_sec: float
    sample_rate: int
    bpm: float
    beats_sec: list[float]
    bars_sec: list[float]
    energy_curve: list[float]
    energy_hop_sec: float
    sections: list[BgmSection]
    peak_ratio: float


def decode_bgm_to_48k_stereo_wav(src_path: str | Path, out_wav_path: str | Path) -> Path:
    """Decode any audio file (mp3, wav, m4a, flac, ogg) to 48 kHz 16-bit stereo PCM WAV."""
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError(f"BGM source file not found: {src}")

    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        resolve_ffmpeg_bin(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "2",
        "-ar",
        str(BGM_SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"FFmpeg BGM decode failed ({proc.returncode}): {proc.stderr.strip()}")
    return out_path


def read_stereo_wav_float32(wav_path: str | Path) -> tuple[np.ndarray, int]:
    """Read a 16-bit or 24-bit WAV into a (N, 2) float32 stereo array in [-1.0, 1.0]."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sr = wf.getframerate()
        sampwidth = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if n_frames == 0:
        return np.zeros((0, 2), dtype=np.float32), sr

    if sampwidth == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 3:
        raw_u8 = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        signed = (
            raw_u8[:, 0].astype(np.int32)
            | (raw_u8[:, 1].astype(np.int32) << 8)
            | (raw_u8[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed >= 0x800000, signed - 0x1000000, signed)
        data = signed.astype(np.float32) / 8388608.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth * 8}-bit")

    if channels == 1:
        stereo = np.stack([data, data], axis=1)
    else:
        reshaped = data.reshape(-1, channels)
        stereo = reshaped[:, :2].copy()
    return stereo, sr


def write_stereo_wav(
    wav_path: str | Path,
    stereo: np.ndarray,
    sample_rate: int = BGM_SAMPLE_RATE,
    bit_depth: int = 24,
) -> Path:
    """Write a (N, 2) float32 stereo array in [-1.0, 1.0] to 16-bit or 24-bit PCM WAV."""
    out = Path(wav_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    clipped = np.clip(stereo, -1.0, 1.0)
    if clipped.ndim == 1:
        clipped = np.stack([clipped, clipped], axis=1)

    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(2)
        wf.setframerate(sample_rate)
        if bit_depth == 16:
            wf.setsampwidth(2)
            pcm16 = np.round(clipped * 32767.0).astype(np.int16)
            wf.writeframes(pcm16.tobytes())
        elif bit_depth == 24:
            wf.setsampwidth(3)
            pcm32 = np.round(clipped * 8388607.0).astype(np.int32).reshape(-1)
            b0 = (pcm32 & 0xFF).astype(np.uint8)
            b1 = ((pcm32 >> 8) & 0xFF).astype(np.uint8)
            b2 = ((pcm32 >> 16) & 0xFF).astype(np.uint8)
            packed = np.stack([b0, b1, b2], axis=1).tobytes()
            wf.writeframes(packed)
        else:
            raise ValueError(f"Unsupported bit_depth: {bit_depth}")
    return out


def _compute_onset_envelope(mono: np.ndarray, sr: int) -> tuple[np.ndarray, float]:
    """Compute positive spectral flux onset strength using pure NumPy STFT."""
    # Decimate to ~24 kHz for fast STFT on 48 kHz audio
    if sr >= 40000:
        mono = mono[::2]
        sr = sr // 2

    frame_len = 1024
    hop_len = 256
    if mono.size < frame_len:
        return np.zeros(1, dtype=np.float32), hop_len / float(sr)

    n_frames = 1 + (mono.size - frame_len) // hop_len
    window = np.hanning(frame_len).astype(np.float32)
    stride = mono.strides[0]
    frames = np.lib.stride_tricks.as_strided(
        mono,
        shape=(n_frames, frame_len),
        strides=(hop_len * stride, stride),
    )
    spec = np.abs(np.fft.rfft(frames * window, axis=1))
    log_spec = np.log1p(spec * 10.0)
    diff = np.diff(log_spec, axis=0, prepend=log_spec[:1])
    flux = np.maximum(0.0, diff).mean(axis=1).astype(np.float32)

    # Local mean subtraction & normalization
    if flux.size > 16:
        kernel = np.ones(15, dtype=np.float32) / 15.0
        local_mean = np.convolve(flux, kernel, mode="same")
        flux = np.maximum(0.0, flux - local_mean)
    max_val = float(flux.max()) if flux.size > 0 else 0.0
    if max_val > 1e-6:
        flux /= max_val
    return flux, hop_len / float(sr)


def _estimate_bpm_and_beats(
    onset_env: np.ndarray,
    hop_sec: float,
    duration_sec: float,
    min_bpm: float = 65.0,
    max_bpm: float = 175.0,
) -> tuple[float, list[float]]:
    """Estimate tempo (BPM) via onset autocorrelation and track beats via dynamic programming."""
    if onset_env.size < 16 or duration_sec < 1.5:
        bpm = 120.0
        step = 60.0 / bpm
        beats = [round(t, 4) for t in np.arange(0.0, duration_sec, step)]
        return bpm, beats

    centered = onset_env - float(onset_env.mean())
    n = centered.size
    fft_size = 1 << (2 * n - 1).bit_length()
    spec = np.fft.rfft(centered, n=fft_size)
    ac = np.fft.irfft(spec * np.conj(spec), n=fft_size)[:n]

    min_lag = max(1, int(round((60.0 / max_bpm) / hop_sec)))
    max_lag = min(n - 1, int(round((60.0 / min_bpm) / hop_sec)))

    if max_lag <= min_lag:
        bpm = 120.0
    else:
        lags = np.arange(min_lag, max_lag + 1)
        bpms = 60.0 / (lags * hop_sec)
        # Mild log-normal prior centered around 115 BPM to avoid octave errors
        prior = np.exp(-0.5 * ((np.log2(bpms / 115.0)) / 0.85) ** 2)
        weighted = ac[lags] * prior
        best_idx = int(np.argmax(weighted))
        best_lag = int(lags[best_idx])
        bpm = float(np.clip(60.0 / (best_lag * hop_sec), min_bpm, max_bpm))

    period_frames = max(2, int(round((60.0 / bpm) / hop_sec)))

    # Dynamic programming beat tracking (Ellis 2007)
    n_frames = onset_env.size
    cum_score = np.zeros(n_frames, dtype=np.float32)
    backlink = np.full(n_frames, -1, dtype=np.int32)
    tightness = 100.0

    search_min = max(1, int(round(period_frames * 0.5)))
    search_max = min(n_frames - 1, int(round(period_frames * 2.0)))

    for i in range(n_frames):
        lo = max(0, i - search_max)
        hi = i - search_min
        if hi < lo:
            cum_score[i] = onset_env[i]
            continue
        prev_indices = np.arange(lo, hi + 1)
        intervals = (i - prev_indices).astype(np.float32)
        penalty = -tightness * (np.log(intervals / float(period_frames)) ** 2)
        scores = cum_score[prev_indices] + penalty
        best_rel = int(np.argmax(scores))
        cum_score[i] = onset_env[i] + float(scores[best_rel])
        backlink[i] = int(prev_indices[best_rel])

    # Backtrack from strongest beat near the end
    tail_start = max(0, n_frames - period_frames * 2)
    curr = tail_start + int(np.argmax(cum_score[tail_start:]))
    beat_frames: list[int] = []
    while curr >= 0:
        beat_frames.append(curr)
        curr = int(backlink[curr])
    beat_frames.reverse()

    beats_sec = [round(f * hop_sec, 4) for f in beat_frames if 0.0 <= f * hop_sec < duration_sec]
    if len(beats_sec) < 2:
        step = 60.0 / bpm
        beats_sec = [round(t, 4) for t in np.arange(0.0, duration_sec, step)]

    return round(bpm, 1), beats_sec


def _compute_energy_curve(
    mono: np.ndarray,
    sr: int,
    hop_sec: float = ANALYSIS_HOP_SEC,
) -> np.ndarray:
    """Compute a smoothed [0.0, 1.0] RMS energy curve at hop_sec resolution."""
    hop_samples = max(1, int(round(sr * hop_sec)))
    n_bins = max(1, int(math.ceil(mono.size / float(hop_samples))))
    padded = np.pad(mono, (0, n_bins * hop_samples - mono.size))
    blocks = padded.reshape(n_bins, hop_samples)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1) + 1e-12)

    # Smooth over ~1.0s (4 bins at 0.25s hop) for musical section phrasing
    if rms.size >= 5:
        kernel = np.array([0.1, 0.2, 0.4, 0.2, 0.1], dtype=np.float32)
        rms = np.convolve(rms, kernel, mode="same")

    p5 = float(np.percentile(rms, 5))
    p95 = float(np.percentile(rms, 95))
    denom = max(p95 - p5, 1e-5)
    norm = np.clip((rms - p5) / denom, 0.0, 1.0)
    return norm.astype(np.float32)


def _segment_bars_into_sections(
    bars_sec: list[float],
    duration_sec: float,
    energy_curve: np.ndarray,
    hop_sec: float,
) -> tuple[list[BgmSection], float]:
    """Classify contiguous 4-beat bars into non_peak, build, peak, and outro sections."""
    boundaries = list(bars_sec)
    if not boundaries or boundaries[0] > 0.05:
        boundaries.insert(0, 0.0)
    if duration_sec - boundaries[-1] > 0.25:
        boundaries.append(round(duration_sec, 4))
    elif boundaries:
        boundaries[-1] = round(duration_sec, 4)

    if len(boundaries) < 2:
        avg_e = float(energy_curve.mean()) if energy_curve.size else 0.5
        return [
            BgmSection(
                index=0,
                kind="non_peak",
                start_sec=0.0,
                end_sec=round(duration_sec, 4),
                avg_energy=round(avg_e, 4),
                bar_start=0,
                bar_end=1,
            )
        ], 0.0

    bar_energies: list[float] = []
    for i in range(len(boundaries) - 1):
        s_idx = int(boundaries[i] / hop_sec)
        e_idx = max(s_idx + 1, int(math.ceil(boundaries[i + 1] / hop_sec)))
        e_idx = min(e_idx, energy_curve.size)
        slice_e = energy_curve[s_idx:e_idx]
        bar_energies.append(float(slice_e.mean()) if slice_e.size else 0.0)

    e_arr = np.array(bar_energies, dtype=np.float32)
    energy_spread = float(e_arr.max() - e_arr.min()) if e_arr.size else 0.0
    peak_thresh = float(np.percentile(e_arr, 68)) if e_arr.size >= 3 else 0.65
    low_thresh = float(np.percentile(e_arr, 42)) if e_arr.size >= 3 else 0.40

    # Classify each bar
    bar_kinds: list[BgmSectionKind] = []
    n_bars = len(bar_energies)
    for i, e in enumerate(bar_energies):
        # If track is flat (lo-fi / ambient), keep it mostly non_peak
        if energy_spread < 0.14:
            bar_kinds.append("outro" if (i == n_bars - 1 and duration_sec > 8.0 and e < float(e_arr.mean()) * 0.8) else "non_peak")
            continue

        if i == n_bars - 1 and duration_sec > 8.0 and e <= low_thresh:
            bar_kinds.append("outro")
        elif e >= peak_thresh:
            bar_kinds.append("peak")
        elif e <= low_thresh:
            bar_kinds.append("non_peak")
        else:
            # Mid-energy: label as build if energy is rising toward a peak
            next_e = bar_energies[i + 1] if i + 1 < n_bars else e
            bar_kinds.append("build" if next_e > e + 0.06 else "non_peak")

    # Merge adjacent bars of the same kind
    sections: list[BgmSection] = []
    cur_kind = bar_kinds[0]
    cur_start_bar = 0

    for i in range(1, n_bars + 1):
        if i == n_bars or bar_kinds[i] != cur_kind:
            seg_e = float(np.mean(bar_energies[cur_start_bar:i]))
            sections.append(
                BgmSection(
                    index=len(sections),
                    kind=cur_kind,
                    start_sec=round(boundaries[cur_start_bar], 4),
                    end_sec=round(boundaries[i], 4),
                    avg_energy=round(seg_e, 4),
                    bar_start=cur_start_bar,
                    bar_end=i,
                )
            )
            if i < n_bars:
                cur_kind = bar_kinds[i]
                cur_start_bar = i

    peak_dur = sum(s.end_sec - s.start_sec for s in sections if s.kind == "peak")
    peak_ratio = round(min(1.0, max(0.0, peak_dur / max(duration_sec, 1e-6))), 3)
    return sections, peak_ratio


def analyze_bgm_track(wav_path: str | Path) -> BgmAnalysisResult:
    """Extract BPM, beat grid, 4-beat bars, RMS energy curve, and peak/non-peak sections."""
    stereo, sr = read_stereo_wav_float32(wav_path)
    if stereo.shape[0] == 0:
        raise ValueError("BGM audio file is empty.")

    duration_sec = stereo.shape[0] / float(sr)
    mono = stereo.mean(axis=1)

    onset_env, onset_hop_sec = _compute_onset_envelope(mono, sr)
    bpm, beats_sec = _estimate_bpm_and_beats(onset_env, onset_hop_sec, duration_sec)

    # Derive 4-beat bar boundaries
    bars_sec = [beats_sec[i] for i in range(0, len(beats_sec), 4)]
    if not bars_sec:
        bar_dur = (60.0 / bpm) * 4.0
        bars_sec = [round(t, 4) for t in np.arange(0.0, duration_sec, bar_dur)]

    energy_curve = _compute_energy_curve(mono, sr, hop_sec=ANALYSIS_HOP_SEC)
    sections, peak_ratio = _segment_bars_into_sections(
        bars_sec=bars_sec,
        duration_sec=duration_sec,
        energy_curve=energy_curve,
        hop_sec=ANALYSIS_HOP_SEC,
    )

    return BgmAnalysisResult(
        duration_sec=round(duration_sec, 4),
        sample_rate=sr,
        bpm=bpm,
        beats_sec=beats_sec,
        bars_sec=bars_sec,
        energy_curve=[round(float(v), 4) for v in energy_curve],
        energy_hop_sec=ANALYSIS_HOP_SEC,
        sections=sections,
        peak_ratio=peak_ratio,
    )
