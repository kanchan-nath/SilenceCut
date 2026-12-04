"""Hybrid Silero ONNX VAD + Breath Killer + Word-Aligned Shorts AI & Emotional Beat Detector."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import torch
from silero_vad import load_silero_vad

from app.config import SAMPLE_RATE_HZ, VAD_WINDOW_SAMPLES
from app.models.schemas import KeptSegment, PauseDecision, SilenceParams, TimelineClipItem, WordTiming

_vad_lock = threading.Lock()
_vad_model = None

FILLER_WORDS = {
    "um",
    "umm",
    "uh",
    "uhh",
    "erm",
    "er",
    "hmm",
    "hm",
    "ah",
    "ahh",
}

EMOTIONAL_PIVOT_WORDS = {
    "wait",
    "stop",
    "secret",
    "truth",
    "but",
    "however",
    "actually",
    "never",
    "literally",
    "shocking",
    "boom",
    "listen",
    "watch",
    "why",
    "what",
    "crazy",
    "mistake",
    "warning",
    "finally",
    "remember",
}


@dataclass
class SilenceDetectionResult:
    intervals: list[tuple[float, float]] = field(default_factory=list)
    pause_decisions: list[PauseDecision] = field(default_factory=list)
    effective_noise_floor_db: float = -36.0
    emotional_beats_count: int = 0
    breaths_removed_count: int = 0
    fillers_removed_count: int = 0


def get_silero_model():
    """Lazily initialize and return the singleton Silero ONNX VAD model (<300 MB RAM)."""
    global _vad_model
    if _vad_model is None:
        with _vad_lock:
            if _vad_model is None:
                _vad_model = load_silero_vad(onnx=True)
    return _vad_model


def _reshape_windows(samples: np.ndarray, window_samples: int) -> np.ndarray:
    pad_rem = samples.size % window_samples
    if pad_rem:
        samples = np.pad(samples, (0, window_samples - pad_rem))
    return samples.reshape(-1, window_samples)


def compute_breath_features(chunks: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compute per-window spectral flatness (0..1) and zero-crossing rate (0..1)."""
    if chunks.size == 0:
        empty = np.empty(0, dtype=np.float32)
        return empty, empty

    window = np.hanning(chunks.shape[1]).astype(np.float32)
    spec = np.abs(np.fft.rfft(chunks * window, axis=1)) + 1e-10
    geo_mean = np.exp(np.mean(np.log(spec), axis=1))
    arith_mean = np.mean(spec, axis=1) + 1e-10
    flatness = np.clip(geo_mean / arith_mean, 0.0, 1.0).astype(np.float32)

    signs = np.signbit(chunks)
    zcr = np.mean(signs[:, 1:] != signs[:, :-1], axis=1).astype(np.float32)
    return flatness, zcr


def compute_window_metrics(
    samples: np.ndarray,
    sample_rate: int = SAMPLE_RATE_HZ,
    window_samples: int = VAD_WINDOW_SAMPLES,
    vad_scorer: Callable[[np.ndarray, int], np.ndarray] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute per-window RMS dBFS and Silero speech probability for 16 kHz mono float32 audio."""
    if samples.size == 0:
        return np.empty(0, dtype=np.float32), np.empty(0, dtype=np.float32)

    chunks = _reshape_windows(samples, window_samples)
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


def resolve_noise_floor_db(
    rms_dbs: np.ndarray,
    params: SilenceParams,
    vad_probs: np.ndarray | None = None,
) -> float:
    """Resolve effective dBFS floor using VAD-guided ambient calibration when auto_noise_floor is enabled."""
    if not params.auto_noise_floor or rms_dbs.size == 0:
        return float(params.noise_floor_db)

    if vad_probs is not None and vad_probs.size == rms_dbs.size:
        ambient_mask = vad_probs < 0.25
        if int(np.sum(ambient_mask)) >= max(3, int(rms_dbs.size * 0.05)):
            ambient_db = float(np.percentile(rms_dbs[ambient_mask], 75))
            return max(-58.0, min(-16.0, ambient_db + 4.0))

    ambient_db = float(np.percentile(rms_dbs, 12))
    return max(-58.0, min(-16.0, ambient_db + 6.0))


def _apply_breath_suppression(
    mask: np.ndarray,
    rms_dbs: np.ndarray,
    vad_probs: np.ndarray,
    flatness: np.ndarray | None,
    zcr: np.ndarray | None,
    window_sec: float,
) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """Suppress breath/inhale bursts that fool VAD inside 0.5s-1.5s silences."""
    if flatness is None or zcr is None or not bool(np.any(mask)):
        return mask, []

    speech_rms = rms_dbs[mask]
    speech_ref_db = float(np.percentile(speech_rms, 80)) if speech_rms.size else -20.0

    breath_like = (
        mask
        & (flatness >= 0.36)
        & (zcr >= 0.14)
        & (rms_dbs <= speech_ref_db - 9.0)
        & (vad_probs < 0.78)
    )
    cleaned = mask & (~breath_like)

    breath_spans: list[tuple[float, float]] = []
    n = len(cleaned)
    idx = 0
    while idx < n:
        if not cleaned[idx]:
            idx += 1
            continue
        start = idx
        while idx < n and cleaned[idx]:
            idx += 1
        end = idx
        dur = (end - start) * window_sec
        if dur <= 0.32:
            seg_flat = float(np.mean(flatness[start:end]))
            seg_rms = float(np.mean(rms_dbs[start:end]))
            if seg_flat >= 0.30 and seg_rms <= speech_ref_db - 7.0:
                cleaned[start:end] = False
                breath_spans.append((start * window_sec, end * window_sec))

    idx = 0
    while idx < n:
        if not breath_like[idx]:
            idx += 1
            continue
        start = idx
        while idx < n and breath_like[idx]:
            idx += 1
        end = idx
        if (end - start) * window_sec >= 0.06:
            breath_spans.append((start * window_sec, end * window_sec))

    return cleaned, breath_spans


def build_kept_intervals_detailed(
    rms_dbs: np.ndarray,
    vad_probs: np.ndarray,
    window_sec: float,
    total_duration_sec: float,
    params: SilenceParams,
    flatness: np.ndarray | None = None,
    zcr: np.ndarray | None = None,
) -> SilenceDetectionResult:
    """Apply hybrid VAD + dB gate, breath killer, non-merging tight margins, and prosody emotional beats."""
    if rms_dbs.size == 0 or total_duration_sec <= 0.0:
        return SilenceDetectionResult(effective_noise_floor_db=float(params.noise_floor_db))

    floor_db = resolve_noise_floor_db(rms_dbs, params, vad_probs=vad_probs)
    mask = (vad_probs >= params.vad_threshold) & (rms_dbs >= floor_db)
    if not bool(np.any(mask)):
        return SilenceDetectionResult(effective_noise_floor_db=round(floor_db, 2))

    breath_spans: list[tuple[float, float]] = []
    if params.suppress_breaths:
        mask, breath_spans = _apply_breath_suppression(
            mask, rms_dbs, vad_probs, flatness, zcr, window_sec
        )
        if not bool(np.any(mask)):
            return SilenceDetectionResult(
                effective_noise_floor_db=round(floor_db, 2),
                breaths_removed_count=len(breath_spans),
            )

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
        return SilenceDetectionResult(
            effective_noise_floor_db=round(floor_db, 2),
            breaths_removed_count=len(breath_spans),
        )

    speech_rms_vals = rms_dbs[mask]
    median_speech_db = float(np.median(speech_rms_vals)) if speech_rms_vals.size else -22.0

    margin_before = params.margin_before_ms / 1000.0
    margin_after = params.margin_after_ms / 1000.0
    target_beat_sec = params.emotional_beat_ms / 1000.0

    pause_decisions: list[PauseDecision] = []
    padded: list[list[float]] = []

    for i, (s, e) in enumerate(filtered):
        eff_before = margin_before
        eff_after = margin_after

        if params.prevent_margin_merge:
            if i > 0:
                prev_gap = s - filtered[i - 1][1]
                eff_before = min(eff_before, max(0.0, prev_gap * 0.35))
            if i + 1 < len(filtered):
                next_gap = filtered[i + 1][0] - e
                eff_after = min(eff_after, max(0.0, next_gap * 0.35))

        padded.append([max(0.0, s - eff_before), min(total_duration_sec, e + eff_after)])

    emotional_count = 0
    breath_cut_count = 0
    for i in range(len(filtered) - 1):
        g_start = filtered[i][1]
        g_end = filtered[i + 1][0]
        gap = max(0.0, g_end - g_start)
        if gap < min_silence_sec:
            continue

        has_breath = any(bs >= g_start - 0.08 and be <= g_end + 0.08 for bs, be in breath_spans)

        w_end = min(len(rms_dbs), max(1, int(round(g_start / window_sec))))
        w_start = max(0, w_end - max(1, int(round(0.35 / window_sec))))
        tail_peak_db = float(np.max(rms_dbs[w_start:w_end])) if w_end > w_start else median_speech_db
        emphasis_db = tail_peak_db - median_speech_db

        gw_start = min(len(rms_dbs), int(round(g_start / window_sec)))
        gw_end = min(len(rms_dbs), max(gw_start + 1, int(round(g_end / window_sec))))
        gap_mean_db = float(np.mean(rms_dbs[gw_start:gw_end])) if gw_end > gw_start else -60.0
        clean_gap = (not has_breath) and (gap_mean_db <= floor_db - 2.0)

        emotion_score = 0.0
        if emphasis_db >= 2.5:
            emotion_score += 0.45
        elif emphasis_db >= 1.2:
            emotion_score += 0.25
        if clean_gap:
            emotion_score += 0.25
        if 0.35 <= gap <= 1.2:
            emotion_score += 0.15
        emotion_score = round(min(1.0, emotion_score), 2)

        if params.preserve_emotional_beats and emotion_score >= 0.60 and gap >= 0.35:
            kept_beat = min(gap * 0.85, target_beat_sec)
            max_allowed_end = padded[i + 1][0] - 0.02
            desired_end = min(total_duration_sec, g_start + kept_beat)
            if desired_end > padded[i][1] and desired_end < max_allowed_end:
                padded[i][1] = desired_end
            emotional_count += 1
            pause_decisions.append(
                PauseDecision(
                    index=len(pause_decisions),
                    start_sec=round(g_start, 3),
                    end_sec=round(g_end, 3),
                    duration_sec=round(gap, 3),
                    action="emotional_beat",
                    kept_beat_ms=int(round(kept_beat * 1000)),
                    reason=f"Emphatic prosody beat (+{emphasis_db:.1f} dB) compressed to {int(round(kept_beat * 1000))}ms",
                    emotion_score=emotion_score,
                )
            )
        elif has_breath:
            breath_cut_count += 1
            pause_decisions.append(
                PauseDecision(
                    index=len(pause_decisions),
                    start_sec=round(g_start, 3),
                    end_sec=round(g_end, 3),
                    duration_sec=round(gap, 3),
                    action="breath_cut",
                    kept_beat_ms=0,
                    reason=f"Breath / inhale ({gap:.2f}s) removed",
                    emotion_score=emotion_score,
                )
            )
        else:
            pause_decisions.append(
                PauseDecision(
                    index=len(pause_decisions),
                    start_sec=round(g_start, 3),
                    end_sec=round(g_end, 3),
                    duration_sec=round(gap, 3),
                    action="cut",
                    kept_beat_ms=0,
                    reason=f"Dead air ({gap:.2f}s) cut for tight pacing",
                    emotion_score=emotion_score,
                )
            )

    merged: list[tuple[float, float]] = []
    for s, e in padded:
        if e <= s:
            continue
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    return SilenceDetectionResult(
        intervals=merged,
        pause_decisions=pause_decisions,
        effective_noise_floor_db=round(floor_db, 2),
        emotional_beats_count=emotional_count,
        breaths_removed_count=max(breath_cut_count, len(breath_spans)),
        fillers_removed_count=0,
    )


def build_kept_intervals(
    rms_dbs: np.ndarray,
    vad_probs: np.ndarray,
    window_sec: float,
    total_duration_sec: float,
    params: SilenceParams,
) -> list[tuple[float, float]]:
    """Apply hybrid VAD + dB gate, hysteresis merging, and margins to produce sorted kept seconds."""
    return build_kept_intervals_detailed(
        rms_dbs, vad_probs, window_sec, total_duration_sec, params
    ).intervals


def detect_speech_intervals_detailed(
    samples: np.ndarray,
    sample_rate: int,
    params: SilenceParams,
    vad_scorer: Callable[[np.ndarray, int], np.ndarray] | None = None,
) -> SilenceDetectionResult:
    """Detect speech intervals + pause/emotion/breath decisions for an audio buffer (Fast VAD+ mode)."""
    if samples.size == 0:
        return SilenceDetectionResult(effective_noise_floor_db=float(params.noise_floor_db))

    duration_sec = samples.size / float(sample_rate)
    chunks = _reshape_windows(samples, VAD_WINDOW_SAMPLES)
    rms_dbs, probs = compute_window_metrics(
        samples,
        sample_rate=sample_rate,
        window_samples=VAD_WINDOW_SAMPLES,
        vad_scorer=vad_scorer,
    )
    flatness, zcr = compute_breath_features(chunks)
    window_sec = VAD_WINDOW_SAMPLES / float(sample_rate)
    return build_kept_intervals_detailed(
        rms_dbs,
        probs,
        window_sec,
        duration_sec,
        params,
        flatness=flatness,
        zcr=zcr,
    )


def detect_speech_intervals(
    samples: np.ndarray,
    sample_rate: int,
    params: SilenceParams,
    vad_scorer: Callable[[np.ndarray, int], np.ndarray] | None = None,
) -> list[tuple[float, float]]:
    """Detect speech intervals (start_sec, end_sec) for an audio buffer."""
    return detect_speech_intervals_detailed(
        samples, sample_rate, params, vad_scorer=vad_scorer
    ).intervals


def _clean_token(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9']+", "", text).lower()


def _snap_word_edges(
    start_sec: float,
    end_sec: float,
    env_dbs: np.ndarray,
    frame_sec: float,
    floor_db: float,
    total_duration_sec: float,
) -> tuple[float, float]:
    """Tighten Whisper word boundaries against the 10ms RMS envelope to eliminate trailing dead air."""
    if env_dbs.size == 0:
        return max(0.0, start_sec), min(total_duration_sec, end_sec)

    i0 = max(0, int(start_sec / frame_sec))
    i1 = min(env_dbs.size, max(i0 + 1, int(np.ceil(end_sec / frame_sec))))
    slice_db = env_dbs[i0:i1]
    active = np.where(slice_db >= floor_db)[0]
    if active.size == 0:
        return max(0.0, start_sec), min(total_duration_sec, end_sec)

    snapped_s = (i0 + int(active[0])) * frame_sec
    snapped_e = min(total_duration_sec, (i0 + int(active[-1]) + 1) * frame_sec)
    if snapped_e <= snapped_s:
        return max(0.0, start_sec), min(total_duration_sec, end_sec)
    return snapped_s, snapped_e


def detect_shorts_ai_intervals(
    samples: np.ndarray,
    sample_rate: int,
    words: list[WordTiming],
    params: SilenceParams,
) -> SilenceDetectionResult:
    """Word-aligned Shorts AI cutter: removes every 0.5s-1s gap, breaths & fillers while keeping emotional beats."""
    duration_sec = samples.size / float(sample_rate) if samples.size else 0.0
    if not words or duration_sec <= 0.0:
        return SilenceDetectionResult(effective_noise_floor_db=float(params.noise_floor_db))

    frame_samples = max(1, int(round(sample_rate * 0.010)))
    frame_sec = frame_samples / float(sample_rate)
    frames = _reshape_windows(samples, frame_samples)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-18)
    env_dbs = (20.0 * np.log10(rms + 1e-9)).astype(np.float32)

    ambient_db = float(np.percentile(env_dbs, 12)) if env_dbs.size else -50.0
    floor_db = (
        max(-56.0, min(-18.0, ambient_db + 5.0))
        if params.auto_noise_floor
        else float(params.noise_floor_db)
    )

    speech_frames = env_dbs[env_dbs >= floor_db]
    median_speech_db = float(np.median(speech_frames)) if speech_frames.size else -22.0

    pause_decisions: list[PauseDecision] = []
    kept_words: list[tuple[float, float, WordTiming]] = []
    fillers_removed = 0

    for w in words:
        raw_s = max(0.0, w.start_ms / 1000.0)
        raw_e = min(duration_sec, max(raw_s + 0.04, w.end_ms / 1000.0))
        tok = _clean_token(w.text)
        if params.remove_fillers and tok in FILLER_WORDS:
            fillers_removed += 1
            pause_decisions.append(
                PauseDecision(
                    index=len(pause_decisions),
                    start_sec=round(raw_s, 3),
                    end_sec=round(raw_e, 3),
                    duration_sec=round(raw_e - raw_s, 3),
                    action="filler_cut",
                    kept_beat_ms=0,
                    reason=f"Filler '{w.text.strip()}' stripped",
                    before_text=w.text.strip(),
                    emotion_score=0.0,
                )
            )
            continue

        snapped_s, snapped_e = _snap_word_edges(
            raw_s, raw_e, env_dbs, frame_sec, floor_db, duration_sec
        )
        kept_words.append((snapped_s, snapped_e, w))

    if not kept_words:
        return SilenceDetectionResult(
            effective_noise_floor_db=round(floor_db, 2),
            pause_decisions=pause_decisions,
            fillers_removed_count=fillers_removed,
        )

    min_silence_sec = params.min_silence_ms / 1000.0
    margin_before = min(params.margin_before_ms / 1000.0, 0.06)
    margin_after = min(params.margin_after_ms / 1000.0, 0.07)
    target_beat_sec = params.emotional_beat_ms / 1000.0

    segments: list[list[float]] = [[
        max(0.0, kept_words[0][0] - margin_before),
        min(duration_sec, kept_words[0][1]),
    ]]
    emotional_count = 0

    for idx in range(len(kept_words) - 1):
        s1, e1, w1 = kept_words[idx]
        s2, e2, w2 = kept_words[idx + 1]
        gap = max(0.0, s2 - e1)

        if gap < min_silence_sec:
            segments[-1][1] = max(segments[-1][1], min(duration_sec, e2))
            continue

        prev_raw = w1.text.strip()
        next_raw = w2.text.strip()
        prev_tok = _clean_token(prev_raw)
        next_tok = _clean_token(next_raw)

        score = 0.0
        reason_parts: list[str] = []

        if prev_raw.endswith("?"):
            score += 0.50
            reason_parts.append("Hook question beat")
        elif prev_raw.endswith("!"):
            score += 0.45
            reason_parts.append("Punchline exclamation beat")
        elif prev_raw.endswith("...") or prev_raw.endswith("—"):
            score += 0.40
            reason_parts.append("Suspense beat")

        if prev_tok in EMOTIONAL_PIVOT_WORDS or next_tok in EMOTIONAL_PIVOT_WORDS:
            score += 0.35
            reason_parts.append(f"Dramatic pivot ('{prev_raw}' → '{next_raw}')")

        f0 = max(0, int(s1 / frame_sec))
        f1 = min(env_dbs.size, max(f0 + 1, int(np.ceil(e1 / frame_sec))))
        word_peak_db = float(np.max(env_dbs[f0:f1])) if f1 > f0 else median_speech_db
        if word_peak_db >= median_speech_db + 2.0:
            score += 0.25
            if not reason_parts:
                reason_parts.append("Vocal emphasis beat")

        g0 = min(env_dbs.size, int(e1 / frame_sec))
        g1 = min(env_dbs.size, max(g0 + 1, int(s2 / frame_sec)))
        gap_db = float(np.mean(env_dbs[g0:g1])) if g1 > g0 else -60.0
        if gap_db <= floor_db - 2.0:
            score += 0.15

        score = round(min(1.0, score), 2)

        if params.preserve_emotional_beats and score >= 0.55 and gap >= 0.25:
            kept_beat = min(gap * 0.85, target_beat_sec)
            eff_before = min(margin_before, max(0.0, (gap - kept_beat) * 0.4))
            segments[-1][1] = min(duration_sec, e1 + kept_beat)
            next_start = max(segments[-1][1] + 0.015, s2 - eff_before)
            if next_start >= e2:
                next_start = s2
            segments.append([next_start, min(duration_sec, e2)])
            emotional_count += 1
            pause_decisions.append(
                PauseDecision(
                    index=len(pause_decisions),
                    start_sec=round(e1, 3),
                    end_sec=round(s2, 3),
                    duration_sec=round(gap, 3),
                    action="emotional_beat",
                    kept_beat_ms=int(round(kept_beat * 1000)),
                    reason=(
                        f"{' · '.join(reason_parts)} → compressed to {int(round(kept_beat * 1000))}ms"
                        if reason_parts
                        else f"Emotional beat → compressed to {int(round(kept_beat * 1000))}ms"
                    ),
                    before_text=prev_raw,
                    after_text=next_raw,
                    emotion_score=score,
                )
            )
        else:
            eff_after = min(margin_after, gap * 0.30)
            eff_before = min(margin_before, gap * 0.30)
            segments[-1][1] = min(duration_sec, e1 + eff_after)
            segments.append([max(0.0, s2 - eff_before), min(duration_sec, e2)])
            pause_decisions.append(
                PauseDecision(
                    index=len(pause_decisions),
                    start_sec=round(e1, 3),
                    end_sec=round(s2, 3),
                    duration_sec=round(gap, 3),
                    action="cut",
                    kept_beat_ms=0,
                    reason=f"Dead air ({gap:.2f}s) removed between words",
                    before_text=prev_raw,
                    after_text=next_raw,
                    emotion_score=score,
                )
            )

    segments[-1][1] = min(duration_sec, segments[-1][1] + margin_after)

    pause_decisions.sort(key=lambda d: d.start_sec)
    for idx, dec in enumerate(pause_decisions):
        dec.index = idx

    final_intervals = [(round(s, 4), round(e, 4)) for s, e in segments if e > s]
    return SilenceDetectionResult(
        intervals=final_intervals,
        pause_decisions=pause_decisions,
        effective_noise_floor_db=round(floor_db, 2),
        emotional_beats_count=emotional_count,
        breaths_removed_count=0,
        fillers_removed_count=fillers_removed,
    )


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
