"""Voice-synced word-to-pop-up caption engine, audio-energy aligner, and OGraf payload builder."""

from __future__ import annotations

import json
import re
from typing import Iterable

import numpy as np

from app.models.schemas import (
    CaptionCue,
    CaptionStyle,
    CaptionSyncStats,
    ChunkingParams,
    WordTiming,
)

_TERMINAL_PUNCT_RE = re.compile(r"[.?!,;:\u0964]$")
_VOWEL_GROUP_RE = re.compile(r"[aeiouy]+", re.IGNORECASE)
_ALNUM_RE = re.compile(r"[^a-zA-Z0-9\u0900-\u097F]+")


def estimate_word_weight(text: str) -> float:
    """Estimate relative spoken duration weight for a word using syllables + character length."""
    cleaned = _ALNUM_RE.sub("", text.strip())
    if not cleaned:
        return 1.0
    syllables = len(_VOWEL_GROUP_RE.findall(cleaned))
    if syllables == 0:
        # Handle Hindi/Devanagari or acronyms by character length
        syllables = max(1, (len(cleaned) + 2) // 3)
    char_factor = max(1.0, len(cleaned) * 0.28)
    return max(1.0, 0.65 * syllables + 0.35 * char_factor)


def normalize_words(words: Iterable[WordTiming]) -> list[WordTiming]:
    """Strip whitespace, drop empty tokens, and guarantee monotonic valid timings."""
    cleaned: list[WordTiming] = []
    for raw in words:
        text = " ".join(raw.text.strip().split())
        if not text:
            continue
        start_ms = max(0, int(raw.start_ms))
        end_ms = max(start_ms + 40, int(raw.end_ms))
        if cleaned and start_ms < cleaned[-1].start_ms:
            start_ms = cleaned[-1].end_ms
            end_ms = max(start_ms + 40, end_ms)
        cleaned.append(
            WordTiming(
                text=text,
                start_ms=start_ms,
                end_ms=end_ms,
                confidence=float(raw.confidence),
                original_text=raw.original_text,
                corrected_by=raw.corrected_by,
                suggestions=list(raw.suggestions),
            )
        )
    return cleaned


def align_words_to_audio(
    words: list[WordTiming],
    samples: np.ndarray,
    sample_rate: int,
    offset_ms: int = 0,
) -> list[WordTiming]:
    """Snap Whisper word edges to 10ms RMS voice energy so words never stretch into dead air."""
    if not words or samples.size == 0 or sample_rate <= 0:
        return words

    frame_samples = max(1, int(round(sample_rate * 0.010)))  # 10ms frames
    pad_rem = samples.size % frame_samples
    buf = np.pad(samples, (0, frame_samples - pad_rem)) if pad_rem else samples
    frames = buf.reshape(-1, frame_samples)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-18)
    env_dbs = (20.0 * np.log10(rms + 1e-9)).astype(np.float32)
    if env_dbs.size == 0:
        return words

    ambient_db = float(np.percentile(env_dbs, 15))
    peak_db = float(np.percentile(env_dbs, 90))
    if peak_db - ambient_db < 6.0:
        # Flat/silent buffer: skip snapping
        return words

    floor_db = max(-54.0, min(peak_db - 14.0, ambient_db + 5.0))
    total_ms = int(round((samples.size / float(sample_rate)) * 1000))

    aligned: list[WordTiming] = []
    for w in words:
        rel_s = max(0, w.start_ms - offset_ms)
        rel_e = min(total_ms, max(rel_s + 40, w.end_ms - offset_ms))
        f0 = max(0, rel_s // 10)
        f1 = min(env_dbs.size, max(f0 + 1, (rel_e + 9) // 10))
        active = np.where(env_dbs[f0:f1] >= floor_db)[0]

        if active.size > 0:
            snapped_s = (f0 + int(active[0])) * 10
            snapped_e = min(total_ms, (f0 + int(active[-1]) + 1) * 10)
            # Only trim dead air if it leaves a valid spoken span (>= 70ms)
            if snapped_e - snapped_s >= 70:
                rel_s = snapped_s
                rel_e = snapped_e

        aligned.append(
            WordTiming(
                text=w.text,
                start_ms=offset_ms + rel_s,
                end_ms=offset_ms + max(rel_s + 50, rel_e),
                confidence=w.confidence,
                original_text=w.original_text,
                corrected_by=w.corrected_by,
                suggestions=list(w.suggestions),
            )
        )
    return aligned


def smooth_word_timings(
    words: Iterable[WordTiming],
    sync_offset_ms: int = 0,
    bridge_gap_ms: int = 140,
    phrase_break_ms: int = 240,
) -> tuple[list[WordTiming], CaptionSyncStats]:
    """Repair Whisper speed spikes (too fast / too slow words) and eliminate inter-word highlight flicker."""
    ordered = normalize_words(words)
    if not ordered:
        return [], CaptionSyncStats()

    # Split into continuous spoken phrases separated by real pauses (> phrase_break_ms)
    phrases: list[list[WordTiming]] = []
    cur: list[WordTiming] = [ordered[0]]
    for w in ordered[1:]:
        gap = w.start_ms - cur[-1].end_ms
        if gap > phrase_break_ms:
            phrases.append(cur)
            cur = [w]
        else:
            cur.append(w)
    phrases.append(cur)

    repaired_count = 0
    smoothed: list[WordTiming] = []

    for phrase in phrases:
        if len(phrase) == 1:
            w = phrase[0]
            dur = w.end_ms - w.start_ms
            weight = estimate_word_weight(w.text)
            # Clamp extreme single-word Whisper stretch (e.g., "the" lasting 1200ms)
            max_reasonable = int(max(450, weight * 380))
            if dur > max_reasonable:
                w = WordTiming(
                    text=w.text,
                    start_ms=w.start_ms,
                    end_ms=w.start_ms + max_reasonable,
                    confidence=w.confidence,
                    original_text=w.original_text,
                    corrected_by=w.corrected_by,
                    suggestions=list(w.suggestions),
                )
                repaired_count += 1
            smoothed.append(w)
            continue

        p_start = phrase[0].start_ms
        p_end = phrase[-1].end_ms
        total_span = max(len(phrase) * 90, p_end - p_start)

        weights = [estimate_word_weight(w.text) for w in phrase]
        total_weight = sum(weights) or float(len(phrase))
        raw_durs = [max(40, w.end_ms - w.start_ms) for w in phrase]

        # Expected syllable-proportional duration for each word in this exact phrase span
        expected_durs = [total_span * (wt / total_weight) for wt in weights]

        # Detect whether Whisper created speed anomalies in this phrase (too fast <90ms or >2.2x off pace)
        anomalous_indices: list[int] = []
        for i, (raw_d, exp_d) in enumerate(zip(raw_durs, expected_durs)):
            ratio = raw_d / max(1.0, exp_d)
            if raw_d < 90 or ratio < 0.45 or ratio > 2.25:
                anomalous_indices.append(i)

        if anomalous_indices:
            repaired_count += len(anomalous_indices)
            # Blend durations: 35% Whisper raw + 65% syllable-proportional for anomalous words,
            # 65% Whisper raw + 35% syllable-proportional for normal neighbors, then re-normalize to total_span.
            blended: list[float] = []
            for i, (raw_d, exp_d) in enumerate(zip(raw_durs, expected_durs)):
                if i in anomalous_indices:
                    val = 0.25 * raw_d + 0.75 * exp_d
                else:
                    val = 0.65 * raw_d + 0.35 * exp_d
                blended.append(max(85.0, val))

            scale = total_span / sum(blended)
            cursor = float(p_start)
            for i, (w, dur_f) in enumerate(zip(phrase, blended)):
                step = dur_f * scale
                s_ms = int(round(cursor))
                e_ms = p_end if i == len(phrase) - 1 else int(round(cursor + step))
                e_ms = max(s_ms + 60, e_ms)
                smoothed.append(
                    WordTiming(
                        text=w.text,
                        start_ms=s_ms,
                        end_ms=e_ms,
                        confidence=w.confidence,
                        original_text=w.original_text,
                        corrected_by=w.corrected_by,
                        suggestions=list(w.suggestions),
                    )
                )
                cursor += step
        else:
            # Phrase timing is already healthy; bridge tiny inter-word dark gaps (< bridge_gap_ms)
            for i, w in enumerate(phrase):
                s_ms = w.start_ms
                e_ms = w.end_ms
                if i + 1 < len(phrase):
                    next_s = phrase[i + 1].start_ms
                    gap = next_s - e_ms
                    if 0 < gap <= bridge_gap_ms:
                        e_ms = next_s
                smoothed.append(
                    WordTiming(
                        text=w.text,
                        start_ms=s_ms,
                        end_ms=max(s_ms + 60, e_ms),
                        confidence=w.confidence,
                        original_text=w.original_text,
                        corrected_by=w.corrected_by,
                        suggestions=list(w.suggestions),
                    )
                )

    # Apply global user sync offset (e.g., -40ms to anticipate voice or +40ms for BT/camera lag)
    if sync_offset_ms != 0:
        shifted: list[WordTiming] = []
        for w in smoothed:
            s_ms = max(0, w.start_ms + sync_offset_ms)
            e_ms = max(s_ms + 60, w.end_ms + sync_offset_ms)
            shifted.append(
                WordTiming(
                    text=w.text,
                    start_ms=s_ms,
                    end_ms=e_ms,
                    confidence=w.confidence,
                    original_text=w.original_text,
                    corrected_by=w.corrected_by,
                    suggestions=list(w.suggestions),
                )
            )
        smoothed = shifted

    # Compute Voice-Sync & Pacing metrics
    durs = [max(1, w.end_ms - w.start_ms) for w in smoothed]
    total_speech_sec = sum(durs) / 1000.0
    avg_wpm = round((len(smoothed) / max(0.25, total_speech_sec)) * 60.0, 1)

    # Measure normalized speed consistency across words (lower variance -> higher sync_score)
    rates = [
        (w.end_ms - w.start_ms) / estimate_word_weight(w.text)
        for w in smoothed
    ]
    mean_rate = float(np.mean(rates)) if rates else 200.0
    cv = float(np.std(rates) / max(1.0, mean_rate)) if len(rates) > 1 else 0.0
    sync_score = int(max(55, min(100, round(100 - cv * 38))))

    stats = CaptionSyncStats(
        avg_wpm=avg_wpm,
        min_word_ms=min(durs),
        max_word_ms=max(durs),
        repaired_words_count=repaired_count,
        sync_score=sync_score,
    )
    return smoothed, stats


def chunk_words_into_cues(
    words: Iterable[WordTiming],
    params: ChunkingParams | None = None,
) -> list[CaptionCue]:
    """Group timed words into punchy pop-up caption cues respecting limits, gaps, and punctuation."""
    cfg = params or ChunkingParams()
    ordered = normalize_words(words)
    if not ordered:
        return []

    cues: list[CaptionCue] = []
    bucket: list[WordTiming] = []

    def _flush() -> None:
        if not bucket:
            return
        start_ms = bucket[0].start_ms
        end_ms = max(bucket[-1].end_ms, start_ms + 120)
        cues.append(
            CaptionCue(
                index=len(cues),
                start_ms=start_ms,
                end_ms=end_ms,
                text=" ".join(w.text for w in bucket),
                words=list(bucket),
            )
        )
        bucket.clear()

    for word in ordered:
        if bucket:
            prev = bucket[-1]
            pause_gap = word.start_ms - prev.end_ms
            candidate_text = " ".join([*(w.text for w in bucket), word.text])
            exceeds_words = len(bucket) >= cfg.max_words_per_cue
            exceeds_chars = len(candidate_text) > cfg.max_chars_per_cue
            exceeds_gap = pause_gap > cfg.max_pause_gap_ms

            if exceeds_words or exceeds_chars or exceeds_gap:
                _flush()

        bucket.append(word)

        if cfg.break_on_punctuation and _TERMINAL_PUNCT_RE.search(word.text):
            _flush()

    _flush()
    return cues


def hex_to_rgb_floats(hex_color: str) -> tuple[float, float, float]:
    """Convert '#rrggbb' to normalized (0.0..1.0) RGB floats for Resolve OGrafLoader color inputs."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return (1.0, 1.0, 1.0)
    r = int(cleaned[0:2], 16) / 255.0
    g = int(cleaned[2:4], 16) / 255.0
    b = int(cleaned[4:6], 16) / 255.0
    return (round(r, 4), round(g, 4), round(b, 4))


def build_ograf_caption_payload(
    cue: CaptionCue,
    style: CaptionStyle,
    timeline_fps: float | None = None,
) -> str:
    """Build the JSON string passed to OGraf's captionPayload property with frame-exact relative ms."""
    cue_start = cue.start_ms
    # Compensate sub-frame quantization when placing onto a Resolve timeline
    frame_shift_ms = 0
    if timeline_fps and timeline_fps > 0:
        snapped_frame = int(round((cue_start / 1000.0) * timeline_fps))
        snapped_start_ms = int(round((snapped_frame / timeline_fps) * 1000.0))
        frame_shift_ms = cue_start - snapped_start_ms

    rel_words = []
    if cue.words:
        for w in cue.words:
            rel_start = max(0, (w.start_ms - cue_start) + frame_shift_ms)
            rel_end = max(rel_start + 40, (w.end_ms - cue_start) + frame_shift_ms)
            rel_words.append(
                {
                    "text": w.text,
                    "startMs": rel_start,
                    "endMs": rel_end,
                }
            )
    else:
        rel_words.append(
            {
                "text": cue.text,
                "startMs": max(0, frame_shift_ms),
                "endMs": max(120, (cue.end_ms - cue_start) + frame_shift_ms),
            }
        )

    payload = {
        "words": rel_words,
        "style": {
            "preset": style.preset,
            "uppercase": style.uppercase,
            "popScale": style.pop_intensity,
            "popDurationMs": 95,
        },
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
