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
    timeout_sec: float | None = None,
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

    effective_timeout = (
        float(timeout_sec)
        if timeout_sec is not None
        else max(120.0, float(duration_sec or 0.0) * 0.5 + 90.0)
    )
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=effective_timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"ffmpeg audio extraction timed out after {effective_timeout:.0f}s for {src.name}"
        ) from exc

    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr.strip()}")
    return out_path


def apply_asr_speech_clarity_filter(
    raw_wav_path: str | Path,
    out_wav_path: str | Path,
    filter_chain: str = ASR_SPEECH_CLARITY_FILTER,
    timeout_sec: float = 180.0,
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
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        return src, False
    if proc.returncode != 0 or not out_path.is_file():
        return src, False
    return out_path, True


ASR_NORMALIZE_FILTER = "highpass=f=80,dynaudnorm=f=150:g=15:p=0.92"


def prepare_asr_audio_16k_mono(
    src_wav_path: str | Path,
    out_wav_path: str | Path,
    normalize: bool = True,
    timeout_sec: float = 180.0,
) -> tuple[Path, bool]:
    """Convert any WAV (e.g. Resolve 48 kHz export) to 16 kHz mono 16-bit PCM WAV.

    When normalize=True, applies a lightweight 1-pass highpass + dynamic normalizer
    so quiet or unclear voices are leveled and boosted before Silero VAD & Whisper.
    Falls back cleanly to plain 16 kHz mono resample if the filter fails.
    """
    src = Path(src_wav_path)
    if not src.is_file():
        raise FileNotFoundError(f"Audio WAV not found: {src}")

    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin = resolve_ffmpeg_bin()

    if normalize:
        cmd_norm = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-vn",
            "-af",
            ASR_NORMALIZE_FILTER,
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
        try:
            proc = subprocess.run(
                cmd_norm,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout_sec,
            )
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 44:
                return out_path, True
        except subprocess.TimeoutExpired:
            pass

    extract_audio_16k_mono(src, out_path, timeout_sec=timeout_sec)
    return out_path, False


def check_audio_has_signal(
    samples: np.ndarray,
    sample_rate: int = SAMPLE_RATE_HZ,
    min_peak: float = 1e-4,
    min_window_rms_db: float = -68.0,
) -> tuple[bool, float, float]:
    """Detect digital silence / muted audio tracks before running Whisper.

    Evaluates peak amplitude and the loudest 1-second RMS window so a 60-min video
    with sparse speech still passes, while a muted/all-zero WAV fails fast instead
    of causing Whisper to hallucinate 'Thank you.' every 30 seconds.

    Returns:
        (has_signal, peak_abs, max_window_rms_db)
    """
    if samples.size == 0:
        return False, 0.0, -120.0

    peak_abs = float(np.max(np.abs(samples)))
    if peak_abs < min_peak:
        return False, peak_abs, -120.0

    win = max(1, int(sample_rate))
    n_full = samples.size // win
    if n_full >= 1:
        framed = samples[: n_full * win].reshape(n_full, win)
        win_rms = np.sqrt(np.mean(framed * framed, axis=1) + 1e-18)
        max_rms = float(np.max(win_rms))
        rem = samples[n_full * win :]
        if rem.size > 0:
            rem_rms = float(np.sqrt(np.mean(rem * rem) + 1e-18))
            max_rms = max(max_rms, rem_rms)
    else:
        max_rms = float(np.sqrt(np.mean(samples * samples) + 1e-18))

    max_win_rms_db = round(20.0 * math.log10(max_rms + 1e-9), 2)
    return (max_win_rms_db >= min_window_rms_db), peak_abs, max_win_rms_db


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


def write_wav_16k_mono(
    out_wav_path: str | Path,
    samples: np.ndarray,
    sample_rate: int = SAMPLE_RATE_HZ,
) -> Path:
    """Write a float32 mono array in [-1.0, 1.0] as a 16-bit PCM WAV file."""
    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return out_path


def assemble_timeline_asr_wav(
    clips,
    out_wav_path: str | Path,
    job_dir: str | Path,
    timeline_fps: float = 24.0,
    extract_fn=extract_audio_16k_mono,
    read_fn=read_wav_float32,
) -> tuple[Path, np.ndarray, int, float, int]:
    """Stitch all timeline clips into one 16 kHz mono WAV preserving timeline offsets & silent gaps.

    Allows running mlx-whisper ONCE per timeline instead of reloading GPU weights for every cut clip.
    Returns:
        (out_wav_path, stitched_samples, sample_rate, total_duration_sec, clip_count)
    """
    valid_clips = []
    for clip in clips:
        if not getattr(clip, "file_path", None):
            continue
        clip_fps = float(getattr(clip, "clip_fps", 0.0) or 0.0)
        if clip_fps <= 0.0:
            clip_fps = timeline_fps or 24.0
        src_start_frame = int(getattr(clip, "src_start_frame", 0) or 0)
        src_end_frame = int(getattr(clip, "src_end_frame", 0) or 0)
        used_frames = max(0, src_end_frame - src_start_frame)
        tl_start = max(0.0, float(getattr(clip, "tl_start", 0.0) or 0.0))
        tl_end = float(getattr(clip, "tl_end", tl_start) or tl_start)
        tl_span_sec = max(0.0, tl_end - tl_start)
        if used_frames > 0:
            clip_duration_sec = used_frames / clip_fps
        elif tl_span_sec > 0.0:
            clip_duration_sec = tl_span_sec
        else:
            continue
        valid_clips.append((clip, clip_fps, src_start_frame, clip_duration_sec))

    if not valid_clips:
        empty = np.zeros(0, dtype=np.float32)
        out = write_wav_16k_mono(out_wav_path, empty, SAMPLE_RATE_HZ)
        return out, empty, SAMPLE_RATE_HZ, 0.0, 0

    valid_clips.sort(key=lambda item: float(item[0].tl_start))
    total_duration_sec = max(
        max(float(c.tl_end) for c, _, _, _ in valid_clips),
        max(float(c.tl_start) + dur for c, _, _, dur in valid_clips),
    )
    total_samples = max(1, int(round(total_duration_sec * SAMPLE_RATE_HZ)))
    stitched = np.zeros(total_samples, dtype=np.float32)
    job_path = Path(job_dir)
    stitched_count = 0

    for idx, (clip, clip_fps, src_start_frame, clip_duration_sec) in enumerate(valid_clips):
        src_start_sec = max(0.0, float(src_start_frame) / clip_fps)
        clip_idx = getattr(clip, "clip_index", idx)
        clip_wav = job_path / f"asr_clip_{clip_idx}_{idx}.wav"
        try:
            extract_fn(clip.file_path, clip_wav, src_start_sec, clip_duration_sec)
            clip_samples, _ = read_fn(clip_wav)
        except RuntimeError:
            # Skip clips without a decodable audio stream (e.g., silent video clips) if others succeed
            if len(valid_clips) > 1:
                continue
            raise
        finally:
            clip_wav.unlink(missing_ok=True)

        if clip_samples.size == 0:
            continue

        start_idx = max(0, int(round(float(clip.tl_start) * SAMPLE_RATE_HZ)))
        max_clip_len = max(1, int(round(clip_duration_sec * SAMPLE_RATE_HZ)))
        seg = clip_samples[:max_clip_len]
        end_idx = start_idx + seg.size
        if end_idx > stitched.size:
            stitched = np.pad(stitched, (0, end_idx - stitched.size))
            total_duration_sec = max(total_duration_sec, end_idx / float(SAMPLE_RATE_HZ))
        stitched[start_idx:end_idx] = seg
        stitched_count += 1

    out = write_wav_16k_mono(out_wav_path, stitched, SAMPLE_RATE_HZ)
    return out, stitched, SAMPLE_RATE_HZ, round(total_duration_sec, 4), stitched_count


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
