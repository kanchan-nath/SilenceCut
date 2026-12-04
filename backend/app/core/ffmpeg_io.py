"""Streaming FFmpeg audio extraction and /tmp lifecycle helpers for SilenceCut."""

from __future__ import annotations

import math
import shutil
import subprocess
import time
import wave
from pathlib import Path

import numpy as np

from app.config import (
    ASR_SPEECH_CLARITY_FILTER,
    SAMPLE_RATE_HZ,
    TEMP_MAX_AGE_SEC,
    TEMP_ROOT,
)


def resolve_ffmpeg_bin() -> str:
    """Return the path to the ffmpeg binary, preferring Homebrew on Apple Silicon."""
    for candidate in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if candidate and Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("ffmpeg binary not found; install via `brew install ffmpeg`.")


def extract_audio_16k_mono(
    file_path: str | Path,
    out_wav_path: str | Path,
    start_sec: float | None = None,
    duration_sec: float | None = None,
) -> Path:
    """Decode only audio as 16 kHz mono 16-bit PCM WAV into /tmp with zero video decode."""
    src = Path(file_path)
    if not src.exists():
        raise FileNotFoundError(f"Media file not found: {src}")

    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [resolve_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error"]
    if start_sec is not None and start_sec > 0:
        cmd.extend(["-ss", f"{start_sec:.6f}"])
    cmd.extend(["-i", str(src), "-vn"])
    if duration_sec is not None and duration_sec > 0:
        cmd.extend(["-t", f"{duration_sec:.6f}"])
    cmd.extend(
        [
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE_HZ),
            "-sample_fmt",
            "s16",
            "-f",
            "wav",
            str(out_path),
        ]
    )

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr.strip()}")
    return out_path


def apply_asr_speech_clarity_filter(
    raw_wav_path: str | Path,
    out_wav_path: str | Path,
    filter_chain: str = ASR_SPEECH_CLARITY_FILTER,
) -> tuple[Path, bool]:
    """Stage 1 ASR-only speech clarity pre-filter (85 Hz HPF + afftdn + dynaudnorm + 3 kHz boost).

    Leaves DaVinci Resolve timeline audio and the raw WAV (used for RMS alignment) untouched.
    Falls back cleanly to raw_wav_path if unavailable or if FFmpeg rejects a filter.
    """
    src = Path(raw_wav_path)
    if not src.is_file():
        return src, False

    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        ffmpeg_bin = resolve_ffmpeg_bin()
    except FileNotFoundError:
        return src, False

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-af",
        filter_chain,
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE_HZ),
        "-sample_fmt",
        "s16",
        "-f",
        "wav",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out_path.is_file():
        return src, False
    return out_path, True


def read_wav_float32(wav_path: str | Path) -> tuple[np.ndarray, int]:
    """Read a mono 16-bit PCM WAV file into a float32 array in [-1.0, 1.0]."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        sampwidth = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got {sampwidth * 8}-bit")

    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    return pcm, sample_rate


def compute_waveform_peaks(samples: np.ndarray, num_bins: int = 400) -> list[float]:
    """Downsample waveform into [0.0, 1.0] peak bins for lightweight UI visualization."""
    if num_bins <= 0 or samples.size == 0:
        return []

    abs_samples = np.abs(samples)
    total = abs_samples.size
    if total <= num_bins:
        return [round(float(v), 4) for v in abs_samples]

    step = math.ceil(total / num_bins)
    padded_len = step * num_bins
    if padded_len > total:
        abs_samples = np.pad(abs_samples, (0, padded_len - total))
    bins = abs_samples.reshape(num_bins, step).max(axis=1)
    return [round(float(v), 4) for v in bins]


def cleanup_job_dir(job_dir: str | Path) -> None:
    """Immediately delete a single job's /tmp working directory."""
    path = Path(job_dir)
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def cleanup_stale_temp_dirs(
    temp_root: Path = TEMP_ROOT,
    max_age_sec: int = TEMP_MAX_AGE_SEC,
) -> int:
    """Remove /tmp/silencecut subdirectories older than max_age_sec; return count removed."""
    if not temp_root.exists():
        return 0
    now = time.time()
    removed = 0
    for child in temp_root.iterdir():
        if not child.is_dir():
            continue
        try:
            age = now - child.stat().st_mtime
            if age >= max_age_sec:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed
