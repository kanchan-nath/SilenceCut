"""Local SFX library indexer, dead-air trimmer, peak-offset detector, and voice-relative leveler."""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from app.config import REPO_ROOT, TEMP_ROOT
from app.core.ffmpeg_io import extract_audio_16k_mono, read_wav_float32, resolve_ffmpeg_bin
from app.core.sfx_schemas import SfxAsset, SfxCategory, SfxSyncMode

SFX_LIBRARY_DIR = REPO_ROOT / "sfx_library"
SFX_CACHE_DIR = SFX_LIBRARY_DIR / ".cache"
SFX_INDEX_FILE = SFX_CACHE_DIR / "sfx_index.json"

SUPPORTED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aif", ".aiff"}
VALID_CATEGORIES: tuple[SfxCategory, ...] = (
    "whoosh",
    "pop",
    "click",
    "riser",
    "hit",
    "ui",
    "ambient",
)

SPEECH_OVERLAP_ATTENUATION_DB = 5.0
MAX_TRUE_PEAK_DBFS = -1.0
DEFAULT_TRIM_THRESHOLD_DB = -45.0
DEFAULT_DIALOGUE_LUFS = -16.0


@dataclass(frozen=True)
class CategoryMixingProfile:
    """Default sync alignment, loudness offset below dialogue, and fade curves."""

    sync_mode: SfxSyncMode
    offset_below_dialogue_db: float
    fade_in_ms: int
    fade_out_ms: int


CATEGORY_PROFILES: dict[SfxCategory, CategoryMixingProfile] = {
    "click": CategoryMixingProfile("start", -17.0, 5, 20),
    "pop": CategoryMixingProfile("start", -16.0, 5, 20),
    "ui": CategoryMixingProfile("start", -16.0, 5, 25),
    "whoosh": CategoryMixingProfile("peak", -13.0, 15, 40),
    "riser": CategoryMixingProfile("peak", -12.0, 30, 20),
    "hit": CategoryMixingProfile("start", -11.0, 5, 50),
    "ambient": CategoryMixingProfile("start", -22.0, 80, 120),
}


@dataclass(frozen=True)
class TrimAndPeakMetrics:
    """Envelope analysis results for an SFX audio signal."""

    trimmed_start_ms: int
    trimmed_end_ms: int
    duration_ms: int
    peak_offset_ms: int
    rms_dbfs: float
    peak_dbfs: float


def ensure_sfx_library_dirs(library_dir: Path = SFX_LIBRARY_DIR) -> None:
    """Ensure all standard SFX category folders and cache dir exist."""
    for category in VALID_CATEGORIES:
        (library_dir / category).mkdir(parents=True, exist_ok=True)
    (library_dir / ".cache").mkdir(parents=True, exist_ok=True)


def _linear_to_dbfs(value: float, floor_db: float = -90.0) -> float:
    if value <= 1e-9:
        return floor_db
    return max(floor_db, 20.0 * math.log10(value))


def analyze_trim_and_peak(
    samples: np.ndarray,
    sample_rate: int,
    sync_mode: SfxSyncMode = "start",
    threshold_db: float = DEFAULT_TRIM_THRESHOLD_DB,
    lead_pad_ms: int = 10,
    tail_pad_ms: int = 20,
    window_ms: int = 20,
) -> TrimAndPeakMetrics:
    """Trim leading/trailing silence and locate the RMS impact peak offset.

    For `sync_mode == "start"`, `peak_offset_ms` is 0 so transient sounds (pops,
    clicks, hits) start directly on the cue timestamp. For `sync_mode == "peak"`,
    `peak_offset_ms` is the offset of the loudest 20 ms RMS window inside the
    trimmed clip so sweeps/whooshes/risers hit their apex on the exact cut frame.
    """
    if samples.size == 0 or sample_rate <= 0:
        return TrimAndPeakMetrics(0, 0, 0, 0, -90.0, -90.0)

    mono = np.asarray(samples, dtype=np.float32)
    if mono.ndim > 1:
        mono = mono.mean(axis=1)

    total_samples = mono.size
    threshold_lin = 10.0 ** (threshold_db / 20.0)

    # Use 5 ms absolute-peak envelope to avoid cutting off subtle tails or triggers.
    env_win = max(1, int(round(sample_rate * 0.005)))
    abs_sig = np.abs(mono)
    n_frames = math.ceil(total_samples / env_win)
    padded = np.pad(abs_sig, (0, n_frames * env_win - total_samples))
    frame_peaks = padded.reshape(n_frames, env_win).max(axis=1)

    active_frames = np.flatnonzero(frame_peaks >= threshold_lin)
    if active_frames.size == 0:
        duration_ms = int(round((total_samples / sample_rate) * 1000.0))
        return TrimAndPeakMetrics(0, duration_ms, duration_ms, 0, -90.0, -90.0)

    lead_samples = int(round((lead_pad_ms / 1000.0) * sample_rate))
    tail_samples = int(round((tail_pad_ms / 1000.0) * sample_rate))

    start_sample = max(0, int(active_frames[0] * env_win) - lead_samples)
    end_sample = min(total_samples, int((active_frames[-1] + 1) * env_win) + tail_samples)

    trimmed = mono[start_sample:end_sample]
    trimmed_start_ms = int(round((start_sample / sample_rate) * 1000.0))
    trimmed_end_ms = int(round((end_sample / sample_rate) * 1000.0))
    duration_ms = max(1, trimmed_end_ms - trimmed_start_ms)

    rms = float(np.sqrt(np.mean(np.square(trimmed), dtype=np.float64)))
    peak = float(np.max(np.abs(trimmed)))
    rms_dbfs = round(_linear_to_dbfs(rms), 2)
    peak_dbfs = round(_linear_to_dbfs(peak), 2)

    if sync_mode == "start" or trimmed.size == 0:
        peak_offset_ms = 0
    else:
        rms_win = max(1, int(round((window_ms / 1000.0) * sample_rate)))
        hop = max(1, rms_win // 2)
        if trimmed.size <= rms_win:
            peak_sample = int(np.argmax(np.abs(trimmed)))
        else:
            best_idx = 0
            best_energy = -1.0
            sq = np.square(trimmed, dtype=np.float64)
            cumsum = np.concatenate(([0.0], np.cumsum(sq)))
            for pos in range(0, trimmed.size - rms_win + 1, hop):
                energy = (cumsum[pos + rms_win] - cumsum[pos]) / rms_win
                if energy > best_energy:
                    best_energy = energy
                    best_idx = pos + (rms_win // 2)
            peak_sample = best_idx
        peak_offset_ms = int(round((peak_sample / sample_rate) * 1000.0))
        peak_offset_ms = min(max(0, peak_offset_ms), duration_ms)

    return TrimAndPeakMetrics(
        trimmed_start_ms=trimmed_start_ms,
        trimmed_end_ms=trimmed_end_ms,
        duration_ms=duration_ms,
        peak_offset_ms=peak_offset_ms,
        rms_dbfs=rms_dbfs,
        peak_dbfs=peak_dbfs,
    )


def measure_integrated_lufs(audio_path: str | Path, fallback_lufs: float = DEFAULT_DIALOGUE_LUFS) -> float:
    """Measure integrated loudness (LUFS) via FFmpeg ebur128 filter."""
    src = Path(audio_path)
    if not src.exists():
        return fallback_lufs

    cmd = [
        resolve_ffmpeg_bin(),
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-i",
        str(src),
        "-filter_complex",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        return fallback_lufs

    # FFmpeg ebur128 summary prints: "    I:         -16.4 LUFS"
    matches = re.findall(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
    if matches:
        try:
            value = float(matches[-1])
            if math.isfinite(value) and -70.0 < value < 0.0:
                return round(value, 2)
        except ValueError:
            pass
    return fallback_lufs


def compute_voice_relative_gain_db(
    category: SfxCategory,
    dialogue_lufs: float,
    asset_lufs: float,
    asset_peak_dbfs: float,
    overlap_speech: bool = False,
    global_gain_offset_db: float = 0.0,
) -> float:
    """Compute safe gain adjustment (dB) so SFX sits cleanly below dialogue.

    Applies category offset below dialogue, extra -5 dB ducking when overlapping
    active speech, and a true-peak ceiling guard at -1.0 dBFS.
    """
    profile = CATEGORY_PROFILES[category]
    target_lufs = dialogue_lufs + profile.offset_below_dialogue_db + global_gain_offset_db
    if overlap_speech:
        target_lufs -= SPEECH_OVERLAP_ATTENUATION_DB

    # Guard against unmeasured/silent assets
    effective_asset_lufs = asset_lufs if -60.0 <= asset_lufs <= -1.0 else -18.0
    gain_db = target_lufs - effective_asset_lufs

    # Prevent clipping: asset_peak_dbfs + gain_db <= MAX_TRUE_PEAK_DBFS
    max_safe_gain_db = MAX_TRUE_PEAK_DBFS - asset_peak_dbfs
    gain_db = min(gain_db, max_safe_gain_db)

    # Keep gain within sane bounds
    gain_db = max(-36.0, min(18.0, gain_db))
    return round(gain_db, 2)


def _extract_tags_from_filename(name: str, category: SfxCategory) -> list[str]:
    stem = Path(name).stem.lower()
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stem) if len(tok) >= 2]
    tags = list(dict.fromkeys([category, *tokens]))
    return tags


def _asset_id(rel_path: str) -> str:
    return hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:12]


def _render_trimmed_cache_wav(
    src_path: Path,
    out_wav: Path,
    start_ms: int,
    duration_ms: int,
) -> Path:
    """Export trimmed 48 kHz stereo 16-bit PCM WAV for Resolve compatibility."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    start_sec = max(0.0, start_ms / 1000.0)
    dur_sec = max(0.02, duration_ms / 1000.0)

    cmd = [
        resolve_ffmpeg_bin(),
        "-nostdin",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start_sec:.6f}",
        "-i",
        str(src_path),
        "-t",
        f"{dur_sec:.6f}",
        "-vn",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-sample_fmt",
        "s16",
        "-f",
        "wav",
        str(out_wav),
    ]
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg trim failed for {src_path.name}: {proc.stderr.strip()}")
    return out_wav


def index_sfx_library(
    library_dir: Path = SFX_LIBRARY_DIR,
    cache_dir: Path | None = None,
    force: bool = False,
) -> list[SfxAsset]:
    """Scan sfx_library/<category>/, strip dead air, detect peaks, and write sfx_index.json."""
    ensure_sfx_library_dirs(library_dir)
    resolved_cache = cache_dir or (library_dir / ".cache")
    resolved_cache.mkdir(parents=True, exist_ok=True)
    index_path = resolved_cache / "sfx_index.json"

    existing_by_source: dict[str, SfxAsset] = {}
    if not force and index_path.is_file():
        try:
            raw = json.loads(index_path.read_text(encoding="utf-8"))
            for item in raw.get("assets", []):
                asset = SfxAsset.model_validate(item)
                if Path(asset.source_path).is_file() and Path(asset.cached_wav_path).is_file():
                    existing_by_source[asset.source_path] = asset
        except Exception:
            existing_by_source = {}

    assets: list[SfxAsset] = []
    probe_dir = TEMP_ROOT / "_sfx_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)

    for category in VALID_CATEGORIES:
        cat_dir = library_dir / category
        if not cat_dir.is_dir():
            continue
        profile = CATEGORY_PROFILES[category]

        for audio_file in sorted(cat_dir.iterdir()):
            if not audio_file.is_file() or audio_file.name.startswith("."):
                continue
            if audio_file.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
                continue

            src_str = str(audio_file.resolve())
            if src_str in existing_by_source:
                assets.append(existing_by_source[src_str])
                continue

            rel_key = f"{category}/{audio_file.name}"
            asset_id = _asset_id(rel_key)
            probe_wav = probe_dir / f"{asset_id}_16k.wav"
            try:
                extract_audio_16k_mono(audio_file, probe_wav)
                samples, sr = read_wav_float32(probe_wav)
                metrics = analyze_trim_and_peak(
                    samples=samples,
                    sample_rate=sr,
                    sync_mode=profile.sync_mode,
                )
                cached_wav = resolved_cache / f"{category}_{asset_id}.wav"
                _render_trimmed_cache_wav(
                    src_path=audio_file,
                    out_wav=cached_wav,
                    start_ms=metrics.trimmed_start_ms,
                    duration_ms=metrics.duration_ms,
                )
                lufs = measure_integrated_lufs(cached_wav, fallback_lufs=metrics.rms_dbfs)
                assets.append(
                    SfxAsset(
                        id=asset_id,
                        name=audio_file.stem,
                        category=category,
                        source_path=src_str,
                        cached_wav_path=str(cached_wav.resolve()),
                        sync_mode=profile.sync_mode,
                        duration_ms=metrics.duration_ms,
                        trimmed_start_ms=metrics.trimmed_start_ms,
                        trimmed_end_ms=metrics.trimmed_end_ms,
                        peak_offset_ms=metrics.peak_offset_ms,
                        integrated_lufs=lufs,
                        peak_dbfs=metrics.peak_dbfs,
                        tags=_extract_tags_from_filename(audio_file.name, category),
                    )
                )
            finally:
                if probe_wav.exists():
                    probe_wav.unlink(missing_ok=True)

    payload = {
        "library_dir": str(library_dir.resolve()),
        "cache_dir": str(resolved_cache.resolve()),
        "assets": [asset.model_dump() for asset in assets],
    }
    index_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return assets


def load_sfx_catalog(
    library_dir: Path = SFX_LIBRARY_DIR,
    cache_dir: Path | None = None,
    auto_index: bool = True,
) -> list[SfxAsset]:
    """Load cached sfx_index.json, optionally indexing if missing."""
    resolved_cache = cache_dir or (library_dir / ".cache")
    index_path = resolved_cache / "sfx_index.json"
    if index_path.is_file():
        try:
            raw = json.loads(index_path.read_text(encoding="utf-8"))
            return [SfxAsset.model_validate(item) for item in raw.get("assets", [])]
        except Exception:
            pass
    if auto_index:
        return index_sfx_library(library_dir=library_dir, cache_dir=resolved_cache, force=False)
    return []


def render_leveled_sfx_clip(
    source_wav_path: str | Path,
    out_wav_path: str | Path,
    category: SfxCategory,
    gain_db: float,
    duration_ms: int,
) -> Path:
    """Render a voice-relative leveled 48 kHz stereo WAV with smooth fade-in/fade-out."""
    src = Path(source_wav_path)
    if not src.is_file():
        raise FileNotFoundError(f"Cached SFX WAV not found: {src}")

    out = Path(out_wav_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    profile = CATEGORY_PROFILES[category]

    dur_sec = max(0.05, duration_ms / 1000.0)
    fade_in_sec = min(profile.fade_in_ms / 1000.0, dur_sec * 0.35)
    fade_out_sec = min(profile.fade_out_ms / 1000.0, dur_sec * 0.45)
    fade_out_start = max(0.0, dur_sec - fade_out_sec)

    af_chain = (
        f"volume={gain_db:.2f}dB,"
        f"afade=t=in:st=0:d={fade_in_sec:.4f},"
        f"afade=t=out:st={fade_out_start:.4f}:d={fade_out_sec:.4f}"
    )

    cmd = [
        resolve_ffmpeg_bin(),
        "-nostdin",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-t",
        f"{dur_sec:.6f}",
        "-af",
        af_chain,
        "-ac",
        "2",
        "-ar",
        "48000",
        "-sample_fmt",
        "s16",
        "-f",
        "wav",
        str(out),
    ]
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg leveling failed for {src.name}: {proc.stderr.strip()}")
    return out


def summarize_catalog_counts(assets: Iterable[SfxAsset]) -> dict[str, int]:
    """Count indexed SFX assets by category."""
    counts: dict[str, int] = {cat: 0 for cat in VALID_CATEGORIES}
    for asset in assets:
        counts[asset.category] = counts.get(asset.category, 0) + 1
    return counts
