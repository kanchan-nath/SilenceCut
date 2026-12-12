"""Unit tests for the 3-Stage Hybrid Accuracy Pipeline (Stage 1 FFmpeg, Stage 2 Priming, Stage 3 Proofread)."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from app.config import DEFAULT_WHISPER_MODEL_KEY
from app.core.ffmpeg_io import apply_asr_speech_clarity_filter
from app.core.proofread import (
    apply_glossary_snap,
    apply_local_ai_proofread,
    apply_script_snap,
    phonetic_similarity,
    run_accuracy_stage3,
)
from app.core.transcribe import (
    build_whisper_initial_prompt,
    select_safe_whisper_model,
    transcribe_wav_local,
)
from app.models.schemas import AccuracyPipelineParams, WordTiming


def _write_test_wav(path: Path, duration_sec: float = 0.5, sr: int = 16000) -> None:
    n = int(duration_sec * sr)
    samples = [int(0.25 * 32767 * math.sin(2 * math.pi * 440.0 * i / sr)) for i in range(n)]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *samples))


def test_stage1_speech_clarity_filter_runs_ffmpeg_and_preserves_wav(tmp_path: Path):
    raw_wav = tmp_path / "raw.wav"
    clean_wav = tmp_path / "clean.wav"
    _write_test_wav(raw_wav)

    out_path, applied = apply_asr_speech_clarity_filter(raw_wav, clean_wav)
    assert applied is True
    assert out_path == clean_wav
    assert clean_wav.is_file()

    with wave.open(str(clean_wav), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 16000
        assert wf.getnframes() > 0


def test_stage2_initial_prompt_and_whisper_decode_options(tmp_path: Path):
    wav = tmp_path / "sample.wav"
    _write_test_wav(wav)

    prompt = build_whisper_initial_prompt(
        topic="Building SilenceCut for DaVinci Resolve",
        glossary=["SilenceCut", "Supabase", "Next.js", "silencecut"],
        reference_script="Today we deploy our FastAPI backend to hackathon judges.",
    )
    assert prompt is not None
    assert "Building SilenceCut for DaVinci Resolve" in prompt
    assert "Supabase" in prompt
    assert "FastAPI" in prompt
    assert len(prompt) <= 580

    captured_kwargs = {}

    def fake_whisper(path: str, **kwargs):
        captured_kwargs.update(kwargs)
        return {
            "language": "en",
            "segments": [
                {
                    "words": [
                        {"word": "Hello", "start": 0.0, "end": 0.25, "probability": 0.95},
                    ]
                }
            ],
        }

    words, resolved_key, _repo, lang, warn = transcribe_wav_local(
        wav,
        model_key=DEFAULT_WHISPER_MODEL_KEY,
        transcribe_fn=fake_whisper,
        available_ram_mb=8000,
        initial_prompt=prompt,
        use_vad=False,
    )
    assert resolved_key == "large-v3-turbo-q4"
    assert lang == "en"
    assert warn is None
    assert len(words) == 1
    assert captured_kwargs["initial_prompt"] == prompt
    assert captured_kwargs["condition_on_previous_text"] is False
    assert isinstance(captured_kwargs["temperature"], tuple)


def test_stage2_ram_guard_steps_down_to_small():
    key, _repo, warn = select_safe_whisper_model("large-v3-turbo-q4", available_ram_mb=1800)
    assert key == "small"
    assert warn is not None


def test_stage3_glossary_snap_merges_misheard_terms_and_preserves_timestamps():
    assert phonetic_similarity("super base", "Supabase") >= 0.80
    assert phonetic_similarity("silence card", "SilenceCut") >= 0.78

    words = [
        WordTiming(text="Using", start_ms=0, end_ms=250, confidence=0.95),
        WordTiming(text="silence", start_ms=260, end_ms=520, confidence=0.61),
        WordTiming(text="card", start_ms=530, end_ms=790, confidence=0.58),
        WordTiming(text="with", start_ms=800, end_ms=950, confidence=0.96),
        WordTiming(text="super", start_ms=960, end_ms=1180, confidence=0.64),
        WordTiming(text="base.", start_ms=1190, end_ms=1450, confidence=0.60),
    ]

    fixed, corrections = apply_glossary_snap(
        words,
        glossary=["SilenceCut", "Supabase"],
        low_confidence_threshold=0.72,
    )
    texts = [w.text for w in fixed]
    assert texts == ["Using", "SilenceCut", "with", "Supabase."]
    # Timestamps span exact merged spoken durations
    assert fixed[1].start_ms == 260
    assert fixed[1].end_ms == 790
    assert fixed[1].original_text == "silence card"
    assert fixed[1].corrected_by == "glossary"
    assert fixed[3].start_ms == 960
    assert fixed[3].end_ms == 1450
    assert len(corrections) == 2


def test_stage3_script_snap_aligns_low_confidence_words_1_to_1():
    words = [
        WordTiming(text="We", start_ms=0, end_ms=180, confidence=0.97),
        WordTiming(text="built", start_ms=190, end_ms=420, confidence=0.94),
        WordTiming(text="a", start_ms=430, end_ms=510, confidence=0.98),
        WordTiming(text="hackers", start_ms=520, end_ms=860, confidence=0.54),
        WordTiming(text="app", start_ms=870, end_ms=1100, confidence=0.95),
    ]
    fixed, corrections = apply_script_snap(
        words,
        reference_script="We built a hackathon app",
        low_confidence_threshold=0.72,
    )
    assert [w.text for w in fixed] == ["We", "built", "a", "hackathon", "app"]
    assert fixed[3].start_ms == 520
    assert fixed[3].end_ms == 860
    assert fixed[3].corrected_by == "script_snap"
    assert len(corrections) == 1


def test_stage3_local_ai_proofread_timestamp_locked_and_ram_guard():
    words = [
        WordTiming(text="Open", start_ms=0, end_ms=250, confidence=0.95),
        WordTiming(text="get", start_ms=260, end_ms=480, confidence=0.59),
        WordTiming(text="hub", start_ms=490, end_ms=710, confidence=0.63),
        WordTiming(text="now", start_ms=720, end_ms=950, confidence=0.96),
    ]
    params = AccuracyPipelineParams(
        topic="GitHub workflow",
        glossary=[],
        enable_ai_proofread=True,
    )

    def fake_llm(_prompt: str) -> str:
        return '[{"i": 1, "to": "GitHub", "reason": "brand name"}, {"i": 2, "to": ""}]'

    fixed, fixes, used, note = apply_local_ai_proofread(
        words,
        params=params,
        generate_fn=fake_llm,
    )
    assert used is True
    assert note is None
    assert [w.text for w in fixed] == ["Open", "GitHub", "now"]
    assert fixed[1].start_ms == 260
    assert fixed[1].end_ms == 710
    assert fixed[1].corrected_by == "ai_proofread"
    assert len(fixes) == 1

    # RAM guard skips gracefully without crashing
    _unchanged, ram_fixes, ram_used, ram_note = apply_local_ai_proofread(
        words,
        params=params,
        generate_fn=None,
        available_ram_mb=1500,
    )
    assert ram_used is False
    assert ram_fixes == []
    assert ram_note is not None and "RAM" in ram_note

    # Full Stage 3 orchestrator report
    out_words, report = run_accuracy_stage3(
        words,
        params=AccuracyPipelineParams(enable_ai_proofread=True),
        clarity_filter_applied=True,
        initial_prompt_used="Topic: GitHub.",
        ai_generate_fn=fake_llm,
    )
    assert report.clarity_filter_applied is True
    assert report.ai_proofread_used is True
    assert len(out_words) >= 3
