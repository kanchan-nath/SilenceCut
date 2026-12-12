"""Selective / sparse SRT parser with character-weighted word timing and procedural Pop SFX synthesis.

Designed for YouTuber-style selective emphasis captions where only key moments from a long video
(e.g., Claude-curated sparse .srt cues) are placed at exact timeline timestamps on upper video
tracks (V5-V12+) with optional synced Pop SFX on an audio track (A3-A8).
"""

from __future__ import annotations

import math
import re
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np

from app.models.schemas import CaptionCue, WordTiming

CaptionSfxStyle = Literal["soft_pop", "bubble_pop", "crisp_tick", "whoosh_pop"]

AUDIO_SAMPLE_RATE = 48000

_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*\n([\s\S]*?)\n```\s*$")
_TAG_RE = re.compile(r"<[^>]+>|\{\\[^}]+\}")
_TS_FULL_RE = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})$")
_TS_SHORT_RE = re.compile(r"^(\d{1,2}):(\d{2})[,.](\d{1,3})$")
_ALNUM_RE = re.compile(r"[^a-zA-Z0-9\u0900-\u097F]+")
_PUNCT_PAUSE_RE = re.compile(r"[,.?!;:\u0964]+$")


@dataclass
class SelectiveSrtParseResult:
    """Parsed sparse SRT cues, flattened word timings, and diagnostics."""

    cues: list[CaptionCue] = field(default_factory=list)
    words: list[WordTiming] = field(default_factory=list)
    span_start_ms: int = 0
    span_end_ms: int = 0
    warnings: list[str] = field(default_factory=list)


def parse_srt_timestamp_ms(raw: str) -> int:
    """Parse `HH:MM:SS,mmm`, `HH:MM:SS.mmm`, or `MM:SS,mmm` into milliseconds."""
    token = raw.strip().split()[0] if raw.strip() else ""
    m_full = _TS_FULL_RE.match(token)
    if m_full:
        hours, mins, secs, ms_raw = m_full.groups()
        millis = int(ms_raw.ljust(3, "0")[:3])
        return (int(hours) * 3600 + int(mins) * 60 + int(secs)) * 1000 + millis

    m_short = _TS_SHORT_RE.match(token)
    if m_short:
        mins, secs, ms_raw = m_short.groups()
        millis = int(ms_raw.ljust(3, "0")[:3])
        return (int(mins) * 60 + int(secs)) * 1000 + millis

    raise ValueError(f"Invalid SRT timestamp: {raw!r}")


def _char_word_weight(word: str) -> float:
    """Character-weighted duration factor so longer words get proportionally more screen time."""
    cleaned = _ALNUM_RE.sub("", word.strip())
    char_len = max(1, len(cleaned))
    # Base floor keeps 1-2 letter words ("I", "to", "is") readable without rushing past them
    weight = 1.25 + (char_len * 0.78)
    if _PUNCT_PAUSE_RE.search(word.strip()):
        weight += 0.65
    return weight


def distribute_words_char_weighted(
    text: str,
    start_ms: int,
    end_ms: int,
    min_word_ms: int = 45,
) -> list[WordTiming]:
    """Split a cue's text into character-weighted WordTiming items spanning [start_ms, end_ms]."""
    tokens = [tok for tok in text.strip().split() if tok]
    if not tokens:
        return []

    safe_start = max(0, int(start_ms))
    safe_end = max(safe_start + max(min_word_ms, 80), int(end_ms))
    total_span = safe_end - safe_start

    if len(tokens) == 1:
        return [
            WordTiming(
                text=tokens[0],
                start_ms=safe_start,
                end_ms=safe_end,
                confidence=1.0,
                corrected_by="user",
            )
        ]

    weights = [_char_word_weight(tok) for tok in tokens]
    total_weight = sum(weights) or float(len(tokens))

    words: list[WordTiming] = []
    cursor = float(safe_start)
    for idx, (tok, wt) in enumerate(zip(tokens, weights)):
        w_start = int(round(cursor))
        step = total_span * (wt / total_weight)
        cursor += step
        if idx == len(tokens) - 1:
            w_end = safe_end
        else:
            w_end = max(w_start + min_word_ms, int(round(cursor)))
            # Prevent overflowing into the end boundary
            remaining = len(tokens) - 1 - idx
            max_allowed = safe_end - (remaining * min_word_ms)
            if max_allowed > w_start:
                w_end = min(w_end, max_allowed)
        words.append(
            WordTiming(
                text=tok,
                start_ms=w_start,
                end_ms=max(w_start + 30, w_end),
                confidence=1.0,
                corrected_by="user",
            )
        )
        # Keep next word's start aligned to previous end for zero-flicker handoff
        cursor = float(words[-1].end_ms)

    return words


def parse_selective_srt(
    srt_text: str,
    *,
    sync_offset_ms: int = 0,
    min_cue_ms: int = 150,
) -> SelectiveSrtParseResult:
    """Parse sparse/selective SRT text into timeline-anchored CaptionCues with character-weighted words.

    Supports UTF-8 BOM, CRLF, markdown code fences from Claude/ChatGPT, HTML/ASS subtitle tags,
    and both comma/dot millisecond separators.
    """
    cleaned = srt_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    fence_match = _FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    if not cleaned:
        raise ValueError("SRT input is empty. Paste selected SRT cues or upload an .srt file.")

    blocks = re.split(r"\n{2,}", cleaned)
    raw_entries: list[tuple[int, int, str]] = []
    warnings: list[str] = []

    for block_idx, block in enumerate(blocks, start=1):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        ts_line_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), -1)
        if ts_line_idx == -1:
            warnings.append(f"Skipped block #{block_idx}: no timestamp line (`-->`) found.")
            continue

        parts = lines[ts_line_idx].split("-->")
        if len(parts) < 2:
            warnings.append(f"Skipped block #{block_idx}: malformed timestamp arrow.")
            continue

        try:
            start_ms = parse_srt_timestamp_ms(parts[0])
            end_ms = parse_srt_timestamp_ms(parts[1])
        except ValueError as exc:
            warnings.append(f"Skipped block #{block_idx}: {exc}")
            continue

        text_lines = lines[ts_line_idx + 1 :]
        text = " ".join(text_lines)
        text = _TAG_RE.sub("", text)
        text = " ".join(text.split()).strip()
        if not text:
            warnings.append(f"Skipped block #{block_idx}: empty caption text.")
            continue

        adj_start = max(0, start_ms + int(sync_offset_ms))
        adj_end = max(adj_start + max(80, int(min_cue_ms)), end_ms + int(sync_offset_ms))
        raw_entries.append((adj_start, adj_end, text))

    if not raw_entries:
        raise ValueError(
            "No valid SRT cues found. Expected blocks like:\n"
            "1\n00:00:12,400 --> 00:00:14,200\nSTOP DOING THIS"
        )

    raw_entries.sort(key=lambda item: (item[0], item[1]))

    cues: list[CaptionCue] = []
    all_words: list[WordTiming] = []
    overlap_count = 0

    for idx, (start_ms, end_ms, text) in enumerate(raw_entries):
        if cues and start_ms < cues[-1].end_ms:
            overlap_count += 1
            # Clamp previous cue end slightly so OGraf clips never collide on the same video track
            prev = cues[-1]
            clamped_prev_end = max(prev.start_ms + 80, start_ms - 10)
            if clamped_prev_end < prev.end_ms:
                prev_words = distribute_words_char_weighted(prev.text, prev.start_ms, clamped_prev_end)
                cues[-1] = CaptionCue(
                    index=prev.index,
                    start_ms=prev.start_ms,
                    end_ms=clamped_prev_end,
                    text=prev.text,
                    words=prev_words,
                )

        cue_words = distribute_words_char_weighted(text, start_ms, end_ms)
        cue = CaptionCue(
            index=idx,
            start_ms=start_ms,
            end_ms=end_ms,
            text=text,
            words=cue_words,
        )
        cues.append(cue)

    for cue in cues:
        all_words.extend(cue.words)

    if overlap_count > 0:
        warnings.append(
            f"Adjusted {overlap_count} overlapping cue boundary(ies) so clips sit cleanly on one track."
        )

    return SelectiveSrtParseResult(
        cues=cues,
        words=all_words,
        span_start_ms=cues[0].start_ms,
        span_end_ms=cues[-1].end_ms,
        warnings=warnings,
    )


def synthesize_caption_pop_sfx_samples(
    sfx_style: CaptionSfxStyle = "soft_pop",
    *,
    volume_db: float = -12.0,
    sample_rate: int = AUDIO_SAMPLE_RATE,
) -> tuple[np.ndarray, int]:
    """Synthesize a crisp 48 kHz stereo pop SFX for selective caption entrances.

    Returns (stereo_float32_array, duration_ms).
    """
    if sfx_style == "bubble_pop":
        dur_sec = 0.105
        n = int(round(dur_sec * sample_rate))
        t = np.linspace(0.0, dur_sec, n, endpoint=False, dtype=np.float64)
        # Snappy upward pitch bend (190 Hz -> 860 Hz)
        freq = 190.0 + 670.0 * (1.0 - np.exp(-t / 0.022))
        phase = 2.0 * math.pi * np.cumsum(freq) / sample_rate
        env = np.sin(math.pi * np.clip(t / 0.012, 0.0, 0.5)) * np.exp(-t / 0.026)
        mono = (0.85 * np.sin(phase) + 0.20 * np.sin(2.0 * phase)) * env

    elif sfx_style == "crisp_tick":
        dur_sec = 0.075
        n = int(round(dur_sec * sample_rate))
        t = np.linspace(0.0, dur_sec, n, endpoint=False, dtype=np.float64)
        # Tight wooden/editorial UI tick
        f1 = 1450.0 * np.exp(-t / 0.018) + 420.0
        phase = 2.0 * math.pi * np.cumsum(f1) / sample_rate
        env = np.clip(t / 0.0025, 0.0, 1.0) * np.exp(-t / 0.013)
        rng = np.random.default_rng(107)
        click_noise = rng.standard_normal(n) * np.exp(-t / 0.004) * 0.25
        mono = (0.82 * np.sin(phase) + click_noise) * env

    elif sfx_style == "whoosh_pop":
        dur_sec = 0.175
        n = int(round(dur_sec * sample_rate))
        t = np.linspace(0.0, dur_sec, n, endpoint=False, dtype=np.float64)
        rng = np.random.default_rng(209)
        noise = rng.standard_normal(n)
        # Smooth airy swoosh envelope peaking at 45ms + warm low-mid pop impact
        freqs = np.fft.rfftfreq(n, d=1.0 / sample_rate)
        spec = np.fft.rfft(noise)
        bp = np.clip((freqs - 500.0) / 400.0, 0.0, 1.0) * np.clip((4800.0 - freqs) / 1400.0, 0.0, 1.0)
        air = np.fft.irfft(spec * bp, n=n)
        air_env = np.sin(math.pi * np.clip(t / dur_sec, 0.0, 1.0)) ** 1.4
        pop_freq = 240.0 + 360.0 * np.exp(-t / 0.030)
        pop_phase = 2.0 * math.pi * np.cumsum(pop_freq) / sample_rate
        pop_env = np.clip(t / 0.006, 0.0, 1.0) * np.exp(-t / 0.036)
        mono = 0.55 * air * air_env + 0.65 * np.sin(pop_phase) * pop_env

    else:  # soft_pop (default)
        dur_sec = 0.115
        n = int(round(dur_sec * sample_rate))
        t = np.linspace(0.0, dur_sec, n, endpoint=False, dtype=np.float64)
        # Warm YouTuber pop: quick rise 230 Hz -> 560 Hz, soft decay
        freq = 230.0 + 330.0 * np.exp(-((t - 0.014) ** 2) / (2.0 * 0.014**2))
        phase = 2.0 * math.pi * np.cumsum(freq) / sample_rate
        env = np.clip(t / 0.005, 0.0, 1.0) * np.exp(-t / 0.028)
        mono = (0.90 * np.sin(phase) + 0.15 * np.sin(2.0 * phase)) * env

    # Zero-click edge fades
    fade_out_n = min(n // 5, max(8, int(round(0.012 * sample_rate))))
    mono[-fade_out_n:] *= np.linspace(1.0, 0.0, fade_out_n)

    peak = float(np.max(np.abs(mono))) or 1.0
    gain = (0.90 / peak) * (10.0 ** (float(volume_db) / 20.0))
    mono_scaled = np.clip(mono * gain, -0.98, 0.98).astype(np.float32)

    stereo = np.stack([mono_scaled, mono_scaled], axis=1)
    duration_ms = int(round(dur_sec * 1000.0))
    return stereo, duration_ms


def write_caption_pop_sfx_wav(
    out_wav_path: str | Path,
    sfx_style: CaptionSfxStyle = "soft_pop",
    *,
    volume_db: float = -12.0,
    sample_rate: int = AUDIO_SAMPLE_RATE,
) -> tuple[Path, int]:
    """Generate and write a 48 kHz 16-bit stereo PCM WAV for caption Pop SFX."""
    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    stereo, duration_ms = synthesize_caption_pop_sfx_samples(
        sfx_style=sfx_style,
        volume_db=volume_db,
        sample_rate=sample_rate,
    )
    pcm16 = (np.clip(stereo, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return out_path, duration_ms
