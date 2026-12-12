"""API contract tests for Phase 2 caption endpoints (rechunk, transcribe, apply)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import WordTiming

client = TestClient(app)


def test_health_includes_whisper_models():
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert "small" in data["whisper_models"]
    assert "large-v3-turbo-q4" in data["whisper_models"]


def test_rechunk_endpoint_groups_words():
    payload = {
        "words": [
            {"text": "Silence", "start_ms": 0, "end_ms": 300},
            {"text": "removed.", "start_ms": 320, "end_ms": 650},
            {"text": "Captions", "start_ms": 700, "end_ms": 1050},
            {"text": "added", "start_ms": 1080, "end_ms": 1400},
        ],
        "chunking": {"max_words_per_cue": 3, "break_on_punctuation": True},
    }
    res = client.post("/api/captions/rechunk", json=payload)
    assert res.status_code == 200
    cues = res.json()["cues"]
    assert len(cues) == 2
    assert cues[0]["text"] == "Silence removed."
    assert cues[1]["text"] == "Captions added"


def test_apply_captions_dispatches_to_bridge():
    mock_exec = AsyncMock(
        return_value={
            "timeline_name": "Timeline 1_SilenceCut",
            "track_index": 2,
            "requested_cues": 1,
            "placed_cues": 1,
            "styled_cues": 1,
        }
    )
    payload = {
        "cues": [
            {
                "index": 0,
                "start_ms": 1000,
                "end_ms": 2200,
                "text": "Build faster",
                "words": [
                    {"text": "Build", "start_ms": 1000, "end_ms": 1500},
                    {"text": "faster", "start_ms": 1520, "end_ms": 2200},
                ],
            }
        ],
        "style": {
            "preset": "hormozi_pop",
            "font_size": 76,
            "base_color": "#ffffff",
            "highlight_color": "#ffe600",
        },
        "track_index": 2,
        "timeline_fps": 24.0,
    }
    with patch("app.api.routes.bridge_manager.execute_command", mock_exec):
        res = client.post("/api/captions/apply", json=payload)

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["placed_cues"] == 1
    assert mock_exec.await_count == 1
    args, kwargs = mock_exec.await_args
    assert args[0] == "insert_captions"
    assert kwargs["payload"]["track_index"] == 2
    assert len(kwargs["payload"]["cues"]) == 1


def test_transcribe_single_file_endpoint_mocked(tmp_path: Path):
    dummy = tmp_path / "demo.mp4"
    dummy.write_bytes(b"fake")

    fake_words = [
        WordTiming(text="Hello", start_ms=0, end_ms=350),
        WordTiming(text="world", start_ms=360, end_ms=780),
    ]

    with (
        patch("app.api.routes.extract_audio_16k_mono"),
        patch("app.api.routes.read_wav_float32", return_value=([0.0] * 16000, 16000)),
        patch(
            "app.api.routes.transcribe_wav_local",
            return_value=(fake_words, "small", "mlx-community/whisper-small-mlx", "en", None),
        ),
    ):
        import numpy as np

        with patch("app.api.routes.read_wav_float32", return_value=(np.full(16000, 0.2, dtype=np.float32), 16000)):
            res = client.post(
                "/api/captions/transcribe",
                json={"source_mode": "file", "file_path": str(dummy), "model_key": "small"},
            )

    assert res.status_code == 200
    data = res.json()
    assert data["model_key"] == "small"
    assert len(data["words"]) == 2
    assert len(data["cues"]) == 1
    assert data["cues"][0]["text"] == "Hello world"
