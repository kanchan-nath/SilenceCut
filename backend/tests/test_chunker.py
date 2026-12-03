"""Unit tests for Phase 2 caption chunker, OGraf payload builder, and Whisper RAM guard."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.chunker import (
    build_ograf_caption_payload,
    chunk_words_into_cues,
    hex_to_rgb_floats,
)
from app.core.transcribe import (
    InsufficientMemoryError,
    select_safe_whisper_model,
    transcribe_wav_local,
)
from app.models.schemas import CaptionStyle, ChunkingParams, WordTiming


def _w(text: str, start_ms: int, end_ms: int) -> WordTiming:
    return WordTiming(text=text, start_ms=start_ms, end_ms=end_ms)


def test_chunker_respects_max_words_and_punctuation():
    words = [
        _w("Build", 0, 220),
        _w("this", 230, 410),
        _w("faster.", 420, 750),
        _w("Zero", 800, 1020),
        _w("cloud", 1040, 1300),
        _w("fees", 1320, 1550),
        _w("ever", 1580, 1850),
    ]
    cues = chunk_words_into_cues(words, ChunkingParams(max_words_per_cue=3, max_chars_per_cue=32))
    assert len(cues) == 3
    assert cues[0].text == "Build this faster."
    assert cues[1].text == "Zero cloud fees"
    assert cues[2].text == "ever"
    assert [c.index for c in cues] == [0, 1, 2]


def test_chunker_breaks_on_pause_gap_and_char_limit():
    words = [
        _w("Superlongword", 0, 300),
        _w("Anotherlongword", 320, 650),
        _w("Short", 1400, 1600),
    ]
    cues = chunk_words_into_cues(
        words,
        ChunkingParams(max_words_per_cue=4, max_chars_per_cue=18, max_pause_gap_ms=350),
    )
    assert len(cues) == 3
    assert cues[0].text == "Superlongword"
    assert cues[1].text == "Anotherlongword"
    assert cues[2].text == "Short"


def test_build_ograf_caption_payload_uses_relative_ms():
    words = [_w("Hello", 2000, 2300), _w("Resolve", 2350, 2750)]
    cues = chunk_words_into_cues(words)
    style = CaptionStyle(preset="hormozi_pop", uppercase=True, pop_intensity=1.15)
    raw = build_ograf_caption_payload(cues[0], style)
    parsed = json.loads(raw)

    assert parsed["words"][0] == {"text": "Hello", "startMs": 0, "endMs": 300}
    assert parsed["words"][1] == {"text": "Resolve", "startMs": 350, "endMs": 750}
    assert parsed["style"]["popScale"] == 1.15
    assert parsed["style"]["uppercase"] is True


def test_hex_to_rgb_floats():
    assert hex_to_rgb_floats("#ff0080") == (1.0, 0.0, 0.502)
    assert hex_to_rgb_floats("#000000") == (0.0, 0.0, 0.0)


def test_ram_guard_steps_down_large_model_when_low():
    key, repo, warning = select_safe_whisper_model("large-v3-turbo-q4", available_ram_mb=2000)
    assert key == "small"
    assert "small" in repo
    assert warning is not None


def test_ram_guard_blocks_under_critical_floor():
    with pytest.raises(InsufficientMemoryError):
        select_safe_whisper_model("small", available_ram_mb=900)


def test_transcribe_wav_local_with_mocked_whisper(tmp_path: Path):
    dummy_wav = tmp_path / "sample.wav"
    dummy_wav.write_bytes(b"RIFF0000WAVE")

    def fake_whisper(path: str, **kwargs):
        assert path == str(dummy_wav)
        assert kwargs["word_timestamps"] is True
        return {
            "language": "en",
            "segments": [
                {
                    "start": 0.0,
                    "end": 1.2,
                    "words": [
                        {"word": " Cut", "start": 0.1, "end": 0.4, "probability": 0.96},
                        {"word": " silence", "start": 0.45, "end": 1.1, "probability": 0.92},
                    ],
                }
            ],
        }

    words, key, repo, lang, warning = transcribe_wav_local(
        dummy_wav,
        model_key="small",
        offset_ms=5000,
        transcribe_fn=fake_whisper,
        available_ram_mb=6000,
    )
    assert key == "small"
    assert "small" in repo
    assert lang == "en"
    assert warning is None
    assert len(words) == 2
    assert words[0].text == "Cut"
    assert words[0].start_ms == 5100
    assert words[1].end_ms == 6100
