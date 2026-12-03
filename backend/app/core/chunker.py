"""Deterministic word-to-pop-up caption cue chunker and OGraf payload builder."""

from __future__ import annotations

import json
import re
from typing import Iterable

from app.models.schemas import CaptionCue, CaptionStyle, ChunkingParams, WordTiming

_TERMINAL_PUNCT_RE = re.compile(r"[.?!,;:\u0964]$")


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
            )
        )
    return cleaned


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


def build_ograf_caption_payload(cue: CaptionCue, style: CaptionStyle) -> str:
    """Build the JSON string passed to OGraf's captionPayload property with relative cue ms."""
    cue_start = cue.start_ms
    rel_words = []
    if cue.words:
        for w in cue.words:
            rel_start = max(0, w.start_ms - cue_start)
            rel_end = max(rel_start + 40, w.end_ms - cue_start)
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
                "startMs": 0,
                "endMs": max(120, cue.end_ms - cue_start),
            }
        )

    payload = {
        "words": rel_words,
        "style": {
            "preset": style.preset,
            "uppercase": style.uppercase,
            "popScale": style.pop_intensity,
            "popDurationMs": 90,
        },
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
