"""Regression tests for AutoSubs-grade long-form (20-60 min) caption transcription & anti-hallucination."""

from __future__ import annotations

import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.bridge.manager import BridgeExecutionError
from app.core import ffmpeg_io, transcribe
from app.main import app


def _write_silence_wav(path: Path, duration_sec: float, sample_rate: int = 16000) -> Path:
    n_frames = int(round(duration_sec * sample_rate))
    pcm = np.zeros(n_frames, dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def _write_speech_islands_wav(
    path: Path,
    duration_sec: float,
    islands: list[tuple[float, float]],
    sample_rate: int = 16000,
    amplitude: float = 0.25,
) -> Path:
    """Create a 16 kHz mono PCM WAV with audible sine-wave speech islands inside silence."""
    n_frames = int(round(duration_sec * sample_rate))
    samples = np.zeros(n_frames, dtype=np.float32)
    for start_s, end_s in islands:
        i0 = max(0, int(round(start_s * sample_rate)))
        i1 = min(n_frames, int(round(end_s * sample_rate)))
        if i1 > i0:
            t = np.arange(i1 - i0, dtype=np.float32) / float(sample_rate)
            samples[i0:i1] = amplitude * np.sin(2.0 * np.pi * 220.0 * t)
    return ffmpeg_io.write_wav_16k_mono(path, samples, sample_rate=sample_rate)


def _energy_vad_scorer(chunks: np.ndarray, _sr: int) -> np.ndarray:
    """Deterministic test VAD scorer: marks windows with RMS > 0.01 as speech (0.92), silence as 0.02."""
    rms = np.sqrt(np.mean(chunks * chunks, axis=1) + 1e-18)
    return np.where(rms > 0.01, 0.92, 0.02).astype(np.float32)


def test_long_audio_auto_chunks_into_3min_passes_with_exact_offsets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fixed-chunk fallback (use_vad=False): a 10-min WAV splits into 4 chunks (180+180+180+60s),
    preserves global ms offsets, flushes Metal memory after each chunk, and deletes temp chunks.
    """
    wav_path = _write_silence_wav(tmp_path / "long_10min.wav", duration_sec=600.0)
    seen_chunks: list[tuple[str, float]] = []
    metal_clears = 0

    def fake_clear() -> None:
        nonlocal metal_clears
        metal_clears += 1

    monkeypatch.setattr(transcribe, "_release_metal_memory", fake_clear)

    def fake_whisper(audio_path: str, **kwargs: Any) -> dict[str, Any]:
        p = Path(audio_path)
        with wave.open(str(p), "rb") as wf:
            dur = wf.getnframes() / float(wf.getframerate())
        seen_chunks.append((p.name, dur))
        idx = len(seen_chunks) - 1
        return {
            "language": "en",
            "segments": [
                {
                    "start": 1.0,
                    "end": 2.0,
                    "text": f"chunk{idx}",
                    "words": [
                        {"word": f"chunk{idx}", "start": 1.0, "end": 2.0, "probability": 0.95}
                    ],
                }
            ],
        }

    words, model_key, _repo, lang, _warn = transcribe.transcribe_wav_local(
        wav_path,
        model_key="base",
        language="en",
        offset_ms=500,
        transcribe_fn=fake_whisper,
        available_ram_mb=8000.0,
        low_power=True,
        use_vad=False,
    )

    assert model_key == "base"
    assert lang == "en"
    assert len(seen_chunks) == 4
    assert [round(d) for _, d in seen_chunks] == [180, 180, 180, 60]
    assert metal_clears == 4

    assert [w.text for w in words] == ["chunk0", "chunk1", "chunk2", "chunk3"]
    assert [w.start_ms for w in words] == [1500, 181500, 361500, 541500]
    assert list(tmp_path.glob("*_chunk_*.wav")) == []


def test_short_audio_stays_single_pass(tmp_path: Path) -> None:
    """Short recordings (<= 4 min) with use_vad=False transcribe in a single pass."""
    wav_path = _write_silence_wav(tmp_path / "short_90s.wav", duration_sec=90.0)
    calls = 0

    def fake_whisper(audio_path: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        assert Path(audio_path) == wav_path
        return {
            "language": "en",
            "segments": [
                {
                    "start": 0.5,
                    "end": 1.0,
                    "text": "hello",
                    "words": [{"word": "hello", "start": 0.5, "end": 1.0, "probability": 0.99}],
                }
            ],
        }

    words, *_ = transcribe.transcribe_wav_local(
        wav_path,
        model_key="base",
        transcribe_fn=fake_whisper,
        available_ram_mb=8000.0,
        use_vad=False,
    )
    assert calls == 1
    assert len(words) == 1
    assert words[0].text == "hello"


def test_vad_speech_bounded_chunking_skips_silence_and_preserves_20min_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AutoSubs-style VAD chunking on a 20-min timeline must skip long silences,
    split strictly on pauses, and keep exact global ms timestamps.
    """
    # 20-minute (1200s) WAV with 3 distinct speech sections separated by minutes of silence
    wav_path = _write_speech_islands_wav(
        tmp_path / "long_20min_vad.wav",
        duration_sec=1200.0,
        islands=[(10.0, 25.0), (400.0, 420.0), (1100.0, 1115.0)],
    )
    chunk_durations: list[float] = []
    seen_kwargs: list[dict[str, Any]] = []

    def fake_whisper(audio_path: str, **kwargs: Any) -> dict[str, Any]:
        seen_kwargs.append(kwargs)
        with wave.open(audio_path, "rb") as wf:
            chunk_durations.append(wf.getnframes() / float(wf.getframerate()))
        idx = len(chunk_durations) - 1
        return {
            "language": "en",
            "segments": [
                {
                    "start": 0.5,
                    "end": 1.5,
                    "text": f"part{idx}",
                    "no_speech_prob": 0.05,
                    "avg_logprob": -0.2,
                    "words": [{"word": f"part{idx}", "start": 0.5, "end": 1.5, "probability": 0.96}],
                }
            ],
        }

    words, *_ = transcribe.transcribe_wav_local(
        wav_path,
        model_key="base",
        language="en",
        transcribe_fn=fake_whisper,
        available_ram_mb=8000.0,
        use_vad=True,
        vad_scorer=_energy_vad_scorer,
    )

    # Exactly 3 speech chunks (long silences completely skipped — total audio sent < 60s out of 1200s)
    assert len(chunk_durations) == 3
    assert sum(chunk_durations) < 60.0
    assert all(kw.get("condition_on_previous_text") is False for kw in seen_kwargs)
    assert [w.text for w in words] == ["part0", "part1", "part2"]
    # Timestamps align to ~10s, ~400s, ~1100s (within padding tolerance)
    assert 9_800 <= words[0].start_ms <= 11_000
    assert 399_800 <= words[1].start_ms <= 401_000
    assert 1_099_800 <= words[2].start_ms <= 1_101_000
    assert list(tmp_path.glob("*_chunk_*.wav")) == []


def test_vad_returns_zero_words_on_pure_silence_never_calls_whisper(tmp_path: Path) -> None:
    """Pure silent WAV with use_vad=True must NEVER invoke Whisper (eliminates 'Thank you.' loops)."""
    wav_path = _write_silence_wav(tmp_path / "pure_silence.wav", duration_sec=60.0)
    whisper_called = False

    def fail_if_called(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal whisper_called
        whisper_called = True
        return {"segments": [{"start": 0.0, "end": 1.0, "text": "Thank you."}]}

    words, *_ = transcribe.transcribe_wav_local(
        wav_path,
        model_key="base",
        transcribe_fn=fail_if_called,
        available_ram_mb=8000.0,
        use_vad=True,
        vad_scorer=_energy_vad_scorer,
    )
    assert whisper_called is False
    assert words == []


def test_anti_hallucination_filter_drops_phantom_thank_you_and_keeps_genuine_speech() -> None:
    """Filter must strip phantom silence hallucinations while keeping genuinely spoken 'Thank you.'"""
    raw = {
        "segments": [
            # Phantom silence hallucination (high no_speech_prob)
            {
                "start": 30.0,
                "end": 31.0,
                "text": "Thank you.",
                "no_speech_prob": 0.82,
                "avg_logprob": -0.95,
                "words": [
                    {"word": "Thank", "start": 30.0, "end": 30.5, "probability": 0.30},
                    {"word": "you.", "start": 30.5, "end": 31.0, "probability": 0.35},
                ],
            },
            # Real spoken sentence
            {
                "start": 35.0,
                "end": 37.0,
                "text": "Welcome back everyone",
                "no_speech_prob": 0.04,
                "avg_logprob": -0.18,
                "words": [
                    {"word": "Welcome", "start": 35.0, "end": 35.6, "probability": 0.98},
                    {"word": "back", "start": 35.6, "end": 36.1, "probability": 0.97},
                    {"word": "everyone", "start": 36.1, "end": 37.0, "probability": 0.96},
                ],
            },
            # Genuine clearly spoken "Thank you." (low no_speech_prob, high confidence)
            {
                "start": 40.0,
                "end": 41.0,
                "text": "Thank you.",
                "no_speech_prob": 0.06,
                "avg_logprob": -0.20,
                "words": [
                    {"word": "Thank", "start": 40.0, "end": 40.5, "probability": 0.95},
                    {"word": "you.", "start": 40.5, "end": 41.0, "probability": 0.96},
                ],
            },
            # Repetitive 30-second phantom hallucination loop even if telemetry was missing
            {"start": 60.0, "end": 61.0, "text": "Thank you.", "no_speech_prob": 0.1, "avg_logprob": -0.3},
            {"start": 90.0, "end": 91.0, "text": "Thank you.", "no_speech_prob": 0.1, "avg_logprob": -0.3},
            {"start": 120.0, "end": 121.0, "text": "Thank you.", "no_speech_prob": 0.1, "avg_logprob": -0.3},
        ]
    }
    words = transcribe._extract_words_from_whisper_result(raw, offset_ms=0)
    texts = [w.text for w in words]
    assert texts == ["Welcome", "back", "everyone", "Thank", "you."]


def test_check_audio_has_signal_rejects_silence_and_accepts_sparse_speech() -> None:
    """Silence guard must reject muted tracks and still accept sparse quiet speech."""
    silent = np.zeros(16000 * 10, dtype=np.float32)
    has_sig, peak, rms_db = ffmpeg_io.check_audio_has_signal(silent, 16000)
    assert has_sig is False
    assert peak == 0.0
    assert rms_db <= -100.0

    # 60s timeline with only 2s of quiet (-40 dBFS) speech
    sparse = np.zeros(16000 * 60, dtype=np.float32)
    t = np.arange(16000 * 2, dtype=np.float32) / 16000.0
    sparse[16000 * 20 : 16000 * 22] = 0.015 * np.sin(2.0 * np.pi * 250.0 * t)
    has_sig2, peak2, rms_db2 = ffmpeg_io.check_audio_has_signal(sparse, 16000)
    assert has_sig2 is True
    assert peak2 > 0.01
    assert rms_db2 > -50.0


def test_resolve_timeline_captions_prefers_native_export_audio_and_guards_silence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve timeline captions must call export_timeline_audio first (AutoSubs-style)
    and reject silent exported audio with HTTP 422 instead of hallucinating 'Thank you.'.
    """
    from app.api import routes

    actions_called: list[str] = []

    async def fake_execute_audible(action: str, payload: dict[str, Any] | None = None, **_kw: Any) -> dict[str, Any]:
        actions_called.append(action)
        assert action == "export_timeline_audio"
        out_dir = Path((payload or {})["outputDir"])
        name = (payload or {})["customName"]
        wav = _write_speech_islands_wav(out_dir / f"{name}.wav", duration_sec=6.0, islands=[(1.0, 4.0)])
        return {
            "timeline_name": "Timeline_1.25x",
            "timeline_fps": 30.0,
            "duration_sec": 6.0,
            "wav_path": str(wav),
        }

    def fake_prepare(src: Path, out: Path, normalize: bool = True, **_kw: Any) -> tuple[Path, bool]:
        out.write_bytes(src.read_bytes())
        return out, True

    def fake_whisper(wav_path: Path, *args: Any, **kwargs: Any) -> tuple[Any, ...]:
        return (
            [transcribe.WordTiming(text="retimed", start_ms=1000, end_ms=1500, confidence=0.97)],
            "base",
            "mlx-community/whisper-base-mlx",
            "en",
            None,
        )

    monkeypatch.setattr(routes.bridge_manager, "execute_command", fake_execute_audible)
    monkeypatch.setattr(routes, "prepare_asr_audio_16k_mono", fake_prepare)
    monkeypatch.setattr(routes, "transcribe_wav_local", fake_whisper)

    client = TestClient(app)
    resp = client.post(
        "/api/captions/transcribe",
        json={"source_mode": "resolve_timeline", "model_key": "base", "low_power_mode": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert actions_called == ["export_timeline_audio"]
    assert body["timeline_name"] == "Timeline_1.25x"
    assert [w["text"] for w in body["words"]] == ["retimed"]

    # Now verify silent exported audio fails fast with HTTP 422
    async def fake_execute_silent(action: str, payload: dict[str, Any] | None = None, **_kw: Any) -> dict[str, Any]:
        out_dir = Path((payload or {})["outputDir"])
        name = (payload or {})["customName"]
        wav = _write_silence_wav(out_dir / f"{name}.wav", duration_sec=6.0)
        return {"timeline_name": "Muted_Timeline", "timeline_fps": 30.0, "wav_path": str(wav)}

    monkeypatch.setattr(routes.bridge_manager, "execute_command", fake_execute_silent)
    resp_silent = client.post(
        "/api/captions/transcribe",
        json={"source_mode": "resolve_timeline", "model_key": "base", "low_power_mode": True},
    )
    assert resp_silent.status_code == 422
    assert "silent or muted" in resp_silent.json()["detail"].lower()


def test_resolve_timeline_captions_falls_back_to_a1_audio_items_when_export_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If export_timeline_audio fails, fallback must prefer Track A1 audio_items over silent V1."""
    from app.api import routes

    a1_wav = _write_speech_islands_wav(tmp_path / "mic_a1.wav", duration_sec=5.0, islands=[(0.5, 3.5)])
    stitched_clip_paths: list[str] = []

    async def fake_execute(action: str, payload: dict[str, Any] | None = None, **_kw: Any) -> dict[str, Any]:
        if action == "export_timeline_audio":
            raise BridgeExecutionError("Unsupported bridge action: export_timeline_audio")
        assert action == "get_timeline_snapshot"
        return {
            "project_name": "Demo",
            "timeline_name": "SeparateAudioTL",
            "timeline_fps": 24.0,
            "timeline_start_frame": 86400,
            "items": [
                {
                    "clip_index": 0,
                    "media_pool_item_id": "mp_v1",
                    "name": "silent_screen.mov",
                    "file_path": str(tmp_path / "silent_screen.mov"),
                    "tl_start": 0.0,
                    "tl_end": 5.0,
                    "src_start_frame": 0,
                    "src_end_frame": 120,
                    "clip_fps": 24.0,
                }
            ],
            "audio_items": [
                {
                    "track_index": 1,
                    "clip_index": 0,
                    "media_pool_item_id": "mp_a1",
                    "name": "mic_a1.wav",
                    "file_path": str(a1_wav),
                    "tl_start": 0.0,
                    "tl_end": 5.0,
                    "src_start_frame": 0,
                    "src_end_frame": 120,
                    "clip_fps": 24.0,
                }
            ],
        }

    def fake_assemble(clips: Any, out_wav: Path, *_args: Any, **_kw: Any) -> tuple[Any, ...]:
        stitched_clip_paths.extend(c.file_path for c in clips)
        out_wav.write_bytes(a1_wav.read_bytes())
        samples, sr = ffmpeg_io.read_wav_float32(out_wav)
        return out_wav, samples, sr, 5.0, len(clips)

    def fake_prepare(src: Path, out: Path, normalize: bool = True, **_kw: Any) -> tuple[Path, bool]:
        out.write_bytes(src.read_bytes())
        return out, True

    def fake_whisper(wav_path: Path, *args: Any, **kwargs: Any) -> tuple[Any, ...]:
        return (
            [transcribe.WordTiming(text="audio_track_a1", start_ms=500, end_ms=1200, confidence=0.95)],
            "base",
            "mlx-community/whisper-base-mlx",
            "en",
            None,
        )

    monkeypatch.setattr(routes.bridge_manager, "execute_command", fake_execute)
    monkeypatch.setattr(routes, "assemble_timeline_asr_wav", fake_assemble)
    monkeypatch.setattr(routes, "prepare_asr_audio_16k_mono", fake_prepare)
    monkeypatch.setattr(routes, "transcribe_wav_local", fake_whisper)

    client = TestClient(app)
    resp = client.post(
        "/api/captions/transcribe",
        json={"source_mode": "resolve_timeline", "model_key": "base", "low_power_mode": True},
    )
    assert resp.status_code == 200
    assert stitched_clip_paths == [str(a1_wav)]
    assert [w["text"] for w in resp.json()["words"]] == ["audio_track_a1"]


def test_ffmpeg_extract_sets_stdin_devnull_and_handles_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FFmpeg audio extraction must never hang forever waiting on stdin or a stalled decode."""
    src_file = tmp_path / "demo.mov"
    src_file.write_bytes(b"fake")
    out_wav = tmp_path / "out.wav"
    captured_kwargs: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> Any:
        captured_kwargs.update(kwargs)
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout", 10))

    monkeypatch.setattr(ffmpeg_io, "resolve_ffmpeg_bin", lambda: "/opt/homebrew/bin/ffmpeg")
    monkeypatch.setattr(ffmpeg_io.subprocess, "run", fake_run)

    with pytest.raises(RuntimeError, match="timed out"):
        ffmpeg_io.extract_audio_16k_mono(src_file, out_wav, duration_sec=60.0, timeout_sec=15.0)

    assert captured_kwargs.get("stdin") is subprocess.DEVNULL
    assert captured_kwargs.get("timeout") == 15.0


def test_health_stays_responsive_during_long_caption_transcription(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/api/health must keep returning 200 OK (busy=True) while /api/captions/transcribe runs."""
    from app.api import routes

    src_wav = _write_speech_islands_wav(tmp_path / "source.wav", duration_sec=5.0, islands=[(0.5, 4.0)])
    entered_whisper = threading.Event()
    release_whisper = threading.Event()

    def fake_extract(_src: Any, out_wav: Path, *_args: Any, **_kwargs: Any) -> Path:
        out_wav.write_bytes(src_wav.read_bytes())
        return out_wav

    def fake_prepare(src: Path, out: Path, normalize: bool = True, **_kw: Any) -> tuple[Path, bool]:
        out.write_bytes(src.read_bytes())
        return out, True

    def slow_whisper(wav_path: Path, *args: Any, **kwargs: Any) -> tuple[Any, ...]:
        entered_whisper.set()
        release_whisper.wait(timeout=5.0)
        return (
            [
                transcribe.WordTiming(
                    text="testing", start_ms=500, end_ms=1000, confidence=0.95
                )
            ],
            "base",
            "mlx-community/whisper-base-mlx",
            "en",
            None,
        )

    monkeypatch.setattr(routes, "extract_audio_16k_mono", fake_extract)
    monkeypatch.setattr(routes, "prepare_asr_audio_16k_mono", fake_prepare)
    monkeypatch.setattr(routes, "transcribe_wav_local", slow_whisper)

    client = TestClient(app)
    transcribe_result: dict[str, Any] = {}

    def run_transcribe() -> None:
        resp = client.post(
            "/api/captions/transcribe",
            json={
                "source_mode": "file",
                "file_path": str(src_wav),
                "model_key": "base",
                "low_power_mode": True,
            },
        )
        transcribe_result["status"] = resp.status_code
        transcribe_result["body"] = resp.json()

    worker = threading.Thread(target=run_transcribe)
    worker.start()

    assert entered_whisper.wait(timeout=3.0), "Transcription worker did not start"

    t0 = time.monotonic()
    health_resp = client.get("/api/health")
    elapsed = time.monotonic() - t0
    assert health_resp.status_code == 200
    assert health_resp.json()["busy"] is True
    assert elapsed < 1.5

    release_whisper.set()
    worker.join(timeout=5.0)
    assert transcribe_result.get("status") == 200
    assert len(transcribe_result["body"]["cues"]) == 1
