"""Hybrid Silero ONNX VAD + RMS dBFS silence detector and multi-clip frame mapper."""

from __future__ import annotations

import threading
from typing import Callable

import numpy as np
import torch
from silero_vad import load_silero_vad

from app.config import SAMPLE_RATE_HZ, VAD_WINDOW_SAMPLES
from app.models.schemas import KeptSegment, SilenceParams, TimelineClipItem

_vad_lock = threading.Lock()
_vad_model = None


def get_silero_model():
    """Lazily initialize and return the singleton Silero ONNX VAD model (<300 MB RAM)."""
    global _vad_model
    if _vad_model is None:
        with _vad_lock:
            if _vad_model is None:
                _vad_model = load_silero_vad(onnx=True)
    return _vad_model


def compute_window_metrics(
    samples: np.ndarray,
    sample_rate: int = SAMPLE_RATE_HZ,
    window_samples: int = VAD_WINDOW_SAMPLES,
    vad_scorer: Callable[[np.ndarray, int], np.ndarray] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute per-window RMS dBFS and Silero speech probability for 16 kHz mono float32 audio."""
    if samples.size == 0:
        return np.empty(0, dtype=np.float32), np.empty(0, dtype=np.float32)

    pad_rem = samples.size % window_samples
    if pad_rem:
        samples = np.pad(samples, (0, window_samples - pad_rem))

    chunks = samples.reshape(-1, window_samples)
    rms = np.sqrt(np.mean(chunks * chunks, axis=1) + 1e-18)
    rms_dbs = (20.0 * np.log10(rms + 1e-9)).astype(np.float32)

    if vad_scorer is not None:
        probs = np.asarray(vad_scorer(chunks, sample_rate), dtype=np.float32)
        return rms_dbs, probs

    model = get_silero_model()
    with _vad_lock:
        model.reset_states()
        prob_list: list[float] = []
        for chunk in chunks:
            tensor = torch.from_numpy(chunk).unsqueeze(0)
            prob = float(model(tensor, sample_rate).item())
            prob_list.append(prob)
    return rms_dbs, np.asarray(prob_list, dtype=np.float32)


def resolve_noise_floor_db(rms_dbs: np.ndarray, params: SilenceParams) -> float:
    """Resolve effective dBFS floor, using 15th percentile + 6 dB when auto_noise_floor is enabled."""
    if not params.auto_noise_floor or rms_dbs.size == 0:
        return float(params.noise_floor_db)
    ambient_db = float(np.percentile(rms_dbs, 15))
    return max(-60.0, min(-15.0, ambient_db + 6.0))


def build_kept_intervals(
    rms_dbs: np.ndarray,
    vad_probs: np.ndarray,
    window_sec: float,
    total_duration_sec: float,
    params: SilenceParams,
) -> list[tuple[float, float]]:
    """Apply hybrid VAD + dB gate, hysteresis merging, and margins to produce sorted kept seconds."""
    if rms_dbs.size == 0 or total_duration_sec <= 0.0:
        return []

    floor_db = resolve_noise_floor_db(rms_dbs, params)
    mask = (vad_probs >= params.vad_threshold) & (rms_dbs >= floor_db)
    if not bool(np.any(mask)):
        return []

    raw_runs: list[tuple[float, float]] = []
    in_run = False
    run_start = 0
    for idx, flag in enumerate(mask):
        if flag and not in_run:
            run_start = idx
            in_run = True
        elif not flag and in_run:
            raw_runs.append((run_start * window_sec, min(total_duration_sec, idx * window_sec)))
            in_run = False
    if in_run:
        raw_runs.append((run_start * window_sec, min(total_duration_sec, len(mask) * window_sec)))

    min_silence_sec = params.min_silence_ms / 1000.0
    bridged: list[list[float]] = []
    for s, e in raw_runs:
        if bridged and (s - bridged[-1][1]) < min_silence_sec:
            bridged[-1][1] = e
        else:
            bridged.append([s, e])

    min_speech_sec = params.min_speech_ms / 1000.0
    filtered = [(s, e) for s, e in bridged if (e - s) >= min_speech_sec]
    if not filtered:
        return []

    margin_before = params.margin_before_ms / 1000.0
    margin_after = params.margin_after_ms / 1000.0
    padded = [
        (max(0.0, s - margin_before), min(total_duration_sec, e + margin_after))
        for s, e in filtered
    ]

    merged: list[tuple[float, float]] = []
    for s, e in padded:
        if e <= s:
            continue
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def detect_speech_intervals(
    samples: np.ndarray,
    sample_rate: int,
    params: SilenceParams,
    vad_scorer: Callable[[np.ndarray, int], np.ndarray] | None = None,
) -> list[tuple[float, float]]:
    """Detect speech intervals (start_sec, end_sec) for an audio buffer."""
    if samples.size == 0:
        return []
    duration_sec = samples.size / float(sample_rate)
    rms_dbs, probs = compute_window_metrics(
        samples,
        sample_rate=sample_rate,
        window_samples=VAD_WINDOW_SAMPLES,
        vad_scorer=vad_scorer,
    )
    window_sec = VAD_WINDOW_SAMPLES / float(sample_rate)
    return build_kept_intervals(rms_dbs, probs, window_sec, duration_sec, params)


def map_clip_intervals_to_kept_segments(
    clip: TimelineClipItem,
    intervals_sec: list[tuple[float, float]],
    start_index: int = 0,
) -> list[KeptSegment]:
    """Map clip-relative kept intervals (seconds) into native clip_fps AppendToTimeline frames."""
    segments: list[KeptSegment] = []
    clip_fps = clip.clip_fps if clip.clip_fps > 0 else 24.0
    idx = start_index
    for s_sec, e_sec in intervals_sec:
        start_frame = clip.src_start_frame + int(round(s_sec * clip_fps))
        end_frame = clip.src_start_frame + int(round(e_sec * clip_fps))
        start_frame = max(clip.src_start_frame, min(clip.src_end_frame, start_frame))
        end_frame = max(clip.src_start_frame, min(clip.src_end_frame, end_frame))
        if end_frame <= start_frame:
            continue
        segments.append(
            KeptSegment(
                index=idx,
                clip_index=clip.clip_index,
                media_pool_item_id=clip.media_pool_item_id,
                name=clip.name,
                file_path=clip.file_path,
                start_sec=round(s_sec, 4),
                end_sec=round(e_sec, 4),
                start_frame=start_frame,
                end_frame=end_frame,
                clip_fps=clip_fps,
            )
        )
        idx += 1
    return segments
