"""TDD tests for Cool / Cloud-SRT Mode: ultra-light models, greedy decoding, and single-pass timeline stitching."""

from __future__ import annotations

import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.config import SUPPORTED_WHISPER_MODELS
from app.core.transcribe import select_safe_whisper_model, transcribe_wav_local


def _write_dummy_pcm_wav(path: Path, n_samples: int = 1600, sample_rate: int = 16000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_samples)
    return path


def test_supported_whisper_models_include_tiny_and_base():
    assert "tiny" in SUPPORTED_WHISPER_MODELS
    assert "base" in SUPPORTED_WHISPER_MODELS
    assert "whisper-tiny-mlx" in SUPPORTED_WHISPER_MODELS["tiny"]
    assert "whisper-base-mlx" in SUPPORTED_WHISPER_MODELS["base"]


def test_select_safe_whisper_model_preserves_tiny_and_base_when_ram_tight():
    # Under MIN_AVAILABLE_RAM_MB (2500) but above CRITICAL_MIN_RAM_MB (1400):
    # tiny and base are lighter than small and must NOT be stepped up to small.
    key_tiny, repo_tiny, warn_tiny = select_safe_whisper_model("tiny", available_ram_mb=1800)
    assert key_tiny == "tiny"
    assert repo_tiny == SUPPORTED_WHISPER_MODELS["tiny"]
    assert warn_tiny is None

    key_base, repo_base, warn_base = select_safe_whisper_model("base", available_ram_mb=1800)
    assert key_base == "base"
    assert repo_base == SUPPORTED_WHISPER_MODELS["base"]
    assert warn_base is None

    # Heavy model still steps down to small
    key_heavy, _, warn_heavy = select_safe_whisper_model("large-v3-turbo-q4", available_ram_mb=1800)
    assert key_heavy == "small"
    assert warn_heavy is not None


def test_transcribe_wav_local_low_power_uses_single_pass_greedy_decoding(tmp_path: Path):
    wav = _write_dummy_pcm_wav(tmp_path / "sample.wav")
    captured_kwargs: dict = {}

    def fake_whisper(audio_path: str, **kwargs):
        captured_kwargs.update(kwargs)
        return {
            "language": "en",
            "segments": [
                {
                    "start": 0.0,
                    "end": 0.5,
                    "text": "hello",
                    "words": [{"word": "hello", "start": 0.0, "end": 0.5, "probability": 0.95}],
                }
            ],
        }

    words, resolved_key, _, lang, _ = transcribe_wav_local(
        wav,
        model_key="base",
        transcribe_fn=fake_whisper,
        available_ram_mb=6000,
        low_power=True,
        use_vad=False,
    )

    assert resolved_key == "base"
    assert lang == "en"
    assert len(words) == 1
    assert captured_kwargs["temperature"] == 0.0
    assert captured_kwargs["condition_on_previous_text"] is False


def test_transcribe_wav_local_standard_mode_keeps_temperature_fallback(tmp_path: Path):
    wav = _write_dummy_pcm_wav(tmp_path / "sample.wav")
    captured_kwargs: dict = {}

    def fake_whisper(audio_path: str, **kwargs):
        captured_kwargs.update(kwargs)
        return {"language": "en", "segments": []}

    transcribe_wav_local(
        wav,
        model_key="small",
        transcribe_fn=fake_whisper,
        available_ram_mb=6000,
        low_power=False,
        use_vad=False,
    )

    assert captured_kwargs["temperature"] == (0.0, 0.2, 0.4, 0.6, 0.8)
    assert captured_kwargs["condition_on_previous_text"] is False


def test_assemble_timeline_asr_wav_stitches_multiple_clips_with_gaps(tmp_path: Path):
    import numpy as np
    from app.core.ffmpeg_io import assemble_timeline_asr_wav, read_wav_float32

    clips = [
        SimpleNamespace(
            clip_index=0,
            file_path=str(tmp_path / "c0.mp4"),
            tl_start=0.0,
            tl_end=0.5,
            src_start_frame=0,
            src_end_frame=12,
            clip_fps=24.0,
        ),
        SimpleNamespace(
            clip_index=1,
            file_path=str(tmp_path / "c1.mp4"),
            tl_start=1.0,
            tl_end=1.5,
            src_start_frame=24,
            src_end_frame=36,
            clip_fps=24.0,
        ),
    ]

    def fake_extract(file_path, out_wav_path, start_sec=None, duration_sec=None):
        _write_dummy_pcm_wav(Path(out_wav_path), n_samples=8000, sample_rate=16000)
        return Path(out_wav_path)

    def fake_read(wav_path):
        # Return 0.5s of constant non-zero audio so we can verify placement & silent gap
        return np.full(8000, 0.25, dtype=np.float32), 16000

    stitched_path = tmp_path / "stitched.wav"
    out_path, samples, sr, total_dur, count = assemble_timeline_asr_wav(
        clips,
        out_wav_path=stitched_path,
        job_dir=tmp_path,
        timeline_fps=24.0,
        extract_fn=fake_extract,
        read_fn=fake_read,
    )

    assert out_path.is_file()
    assert sr == 16000
    assert count == 2
    assert pytest.approx(total_dur, abs=0.01) == 1.5
    assert samples.size == 24000
    # Clip 0 active at [0.0s..0.5s]
    assert float(np.max(np.abs(samples[:8000]))) > 0.2
    # Silent gap at [0.5s..1.0s]
    assert float(np.max(np.abs(samples[8000:16000]))) == 0.0
    # Clip 1 active at [1.0s..1.5s]
    assert float(np.max(np.abs(samples[16000:24000]))) > 0.2

    # Verify the written WAV file matches
    disk_samples, disk_sr = read_wav_float32(out_path)
    assert disk_sr == 16000
    assert disk_samples.size == 24000


def test_resolve_timeline_transcribe_calls_whisper_once_for_many_clips(tmp_path: Path):
    import numpy as np
    from fastapi.testclient import TestClient
    from app.main import app
    from app.models.schemas import WordTiming

    client = TestClient(app)
    snapshot = {
        "project_name": "Demo",
        "timeline_name": "CutTimeline",
        "timeline_fps": 24.0,
        "items": [
            {
                "clip_index": i,
                "media_pool_item_id": f"m{i}",
                "name": f"clip_{i}.mp4",
                "file_path": str(tmp_path / f"clip_{i}.mp4"),
                "tl_start": float(i),
                "tl_end": float(i + 0.8),
                "src_start_frame": 0,
                "src_end_frame": 19,
                "clip_fps": 24.0,
            }
            for i in range(5)
        ],
    }

    fake_words = [
        WordTiming(text="Cool", start_ms=100, end_ms=350),
        WordTiming(text="mode", start_ms=1100, end_ms=1450),
    ]

    mock_bridge = AsyncMock(return_value=snapshot)

    def fake_assemble(clips, out_wav_path, job_dir, timeline_fps=24.0):
        import struct, math

        n = 16000 * 5
        pcm = struct.pack(f"<{n}h", *(int(0.25 * 32767 * math.sin(2 * math.pi * 220 * i / 16000)) for i in range(n)))
        Path(out_wav_path).parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(pcm)
        return Path(out_wav_path), np.full(n, 0.2, dtype=np.float32), 16000, 4.8, len(clips)

    with (
        patch("app.api.routes.bridge_manager.execute_command", mock_bridge),
        patch("app.api.routes.assemble_timeline_asr_wav", side_effect=fake_assemble),
        patch("app.api.routes.apply_asr_speech_clarity_filter") as mock_clarity,
        patch(
            "app.api.routes.transcribe_wav_local",
            return_value=(fake_words, "base", "mlx-community/whisper-base-mlx", "en", None),
        ) as mock_whisper,
    ):
        res = client.post(
            "/api/captions/transcribe",
            json={
                "source_mode": "resolve_timeline",
                "model_key": "base",
                "low_power_mode": True,
                "accuracy": {"speech_clarity_filter": True, "enable_ai_proofread": True},
            },
        )

    assert res.status_code == 200
    body = res.json()
    assert body["model_key"] == "base"
    assert body["single_pass_stitched"] is True
    assert body["clips_stitched"] == 5
    assert body["low_power_mode"] is True
    # Whisper called ONCE for all 5 clips instead of 5 times!
    assert mock_whisper.call_count == 1
    assert mock_whisper.call_args.kwargs.get("low_power") is True
    # Stage 1 clarity filter skipped in low_power_mode
    assert mock_clarity.call_count == 0
