"""Tests for Selective / Sparse SRT Word-Pop Captions and procedural Pop SFX."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.selective_srt import (
    AUDIO_SAMPLE_RATE,
    distribute_words_char_weighted,
    parse_selective_srt,
    write_caption_pop_sfx_wav,
)
from app.main import app


def test_parse_selective_srt_handles_bom_fences_tags_and_short_timestamps() -> None:
    raw = (
        "\ufeff```srt\r\n"
        "1\r\n"
        "00:00:08,200 --> 00:00:09,900\r\n"
        "<b>STOP</b> DOING THIS\r\n"
        "\r\n"
        "2\r\n"
        "01:12.100 --> 01:14.000\r\n"
        "{\\an8}ZERO CLOUD\r\n"
        "COST\r\n"
        "```\r\n"
    )
    res = parse_selective_srt(raw)
    assert len(res.cues) == 2
    assert res.cues[0].start_ms == 8200
    assert res.cues[0].end_ms == 9900
    assert res.cues[0].text == "STOP DOING THIS"
    assert res.cues[1].start_ms == 72100
    assert res.cues[1].end_ms == 74000
    assert res.cues[1].text == "ZERO CLOUD COST"
    assert res.span_start_ms == 8200
    assert res.span_end_ms == 74000
    assert len(res.words) == 6


def test_parse_selective_srt_sorts_and_clamps_overlaps() -> None:
    raw = (
        "2\n"
        "00:00:10,000 --> 00:00:12,000\n"
        "SECOND CUE\n\n"
        "1\n"
        "00:00:08,000 --> 00:00:10,500\n"
        "FIRST CUE\n"
    )
    res = parse_selective_srt(raw)
    assert len(res.cues) == 2
    assert res.cues[0].text == "FIRST CUE"
    assert res.cues[1].text == "SECOND CUE"
    assert res.cues[0].end_ms < res.cues[1].start_ms
    assert any("overlapping" in w.lower() for w in res.warnings)


def test_parse_selective_srt_empty_raises() -> None:
    with pytest.raises(ValueError):
        parse_selective_srt("   \n\n  ")


def test_distribute_words_char_weighted_proportional_and_contiguous() -> None:
    words = distribute_words_char_weighted("I EXTRAORDINARY", 1000, 2600)
    assert len(words) == 2
    short_dur = words[0].end_ms - words[0].start_ms
    long_dur = words[1].end_ms - words[1].start_ms
    assert long_dur > short_dur * 2
    assert words[0].start_ms == 1000
    assert words[0].end_ms == words[1].start_ms
    assert words[-1].end_ms == 2600


@pytest.mark.parametrize("sfx_style", ["soft_pop", "bubble_pop", "crisp_tick", "whoosh_pop"])
def test_write_caption_pop_sfx_wav_valid_pcm(tmp_path: Path, sfx_style: str) -> None:
    out_file = tmp_path / f"{sfx_style}.wav"
    path, duration_ms = write_caption_pop_sfx_wav(out_file, sfx_style=sfx_style, volume_db=-12.0)  # type: ignore[arg-type]
    assert path.exists()
    assert duration_ms >= 50
    with wave.open(str(path), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == AUDIO_SAMPLE_RATE
        assert wf.getnframes() > 0


def test_api_parse_selective_srt_and_sfx_preview() -> None:
    client = TestClient(app)
    resp = client.post(
        "/api/captions/parse-selective-srt",
        json={
            "srt_text": "1\n00:00:05,000 --> 00:00:06,500\nHELLO WORLD\n",
            "sync_offset_ms": 100,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_cues"] == 1
    assert data["total_words"] == 2
    assert data["cues"][0]["start_ms"] == 5100
    assert data["cues"][0]["end_ms"] == 6600

    wav_resp = client.get("/api/captions/sfx-preview/soft_pop?volume_db=-10")
    assert wav_resp.status_code == 200
    assert wav_resp.headers["content-type"].startswith("audio/wav")
    assert wav_resp.content[:4] == b"RIFF"


def test_api_apply_captions_on_v7_with_pop_sfx(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from app.api import routes

    bridge_calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_execute(
        action: str, payload: dict[str, Any] | None = None, timeout_sec: float = 60.0
    ) -> dict[str, Any]:
        payload = payload or {}
        bridge_calls.append((action, payload))
        if action == "insert_captions":
            return {
                "placed_cues": len(payload["cues"]),
                "track_index": payload["track_index"],
                "timeline_name": "Timeline 1",
            }
        if action == "apply_sfx":
            return {
                "placed_clips": len(payload["clips"]),
                "track_index": payload["clips"][0]["trackIndex"],
            }
        raise AssertionError(f"Unexpected action: {action}")

    monkeypatch.setattr(routes.bridge_manager, "execute_command", fake_execute)
    monkeypatch.setattr(routes, "get_project_media_dir", lambda *parts: tmp_path)

    client = TestClient(app)
    resp = client.post(
        "/api/captions/apply",
        json={
            "cues": [
                {
                    "index": 0,
                    "start_ms": 8200,
                    "end_ms": 9900,
                    "text": "STOP DOING THIS",
                    "words": [
                        {"text": "STOP", "start_ms": 8200, "end_ms": 8700, "confidence": 1.0},
                        {"text": "DOING", "start_ms": 8700, "end_ms": 9300, "confidence": 1.0},
                        {"text": "THIS", "start_ms": 9300, "end_ms": 9900, "confidence": 1.0},
                    ],
                }
            ],
            "style": {
                "preset": "word_reveal",
                "font_size": 82,
                "base_color": "#ffffff",
                "highlight_color": "#ffe600",
                "stroke_color": "#000000",
                "stroke_width": 5,
                "box_enabled": False,
                "box_color": "#111827",
                "y_percent": 72,
                "pop_intensity": 1.18,
                "uppercase": True,
            },
            "track_index": 7,
            "timeline_fps": 24.0,
            "enable_pop_sfx": True,
            "sfx_track_index": 4,
            "sfx_style": "bubble_pop",
            "sfx_volume_db": -12.0,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["placed_cues"] == 1
    assert body["track_index"] == 7
    assert body["placed_sfx_clips"] == 1
    assert body["sfx_track_index"] == 4
    assert body["sfx_style"] == "bubble_pop"

    actions = [a for a, _ in bridge_calls]
    assert actions == ["insert_captions", "apply_sfx"]
    assert bridge_calls[0][1]["track_index"] == 7
    sfx_clip = bridge_calls[1][1]["clips"][0]
    assert sfx_clip["trackIndex"] == 4
    assert abs(sfx_clip["offsetSec"] - 8.2) < 1e-6
    assert Path(sfx_clip["filePath"]).exists()


def test_word_pop_alignment_has_no_vertical_shift() -> None:
    """Regression guard: individual words must stay locked on one horizontal baseline."""
    repo_root = Path(__file__).resolve().parents[2]
    ograf_js = (repo_root / "resolve" / "ograf" / "SilenceCutPopUp" / "SilenceCutPopUp.js").read_text(
        encoding="utf-8"
    )
    preview_tsx = (repo_root / "frontend" / "src" / "components" / "CaptionPreview.tsx").read_text(
        encoding="utf-8"
    )

    assert "transform-origin: 50% 82%" in ograf_js
    assert 'transformOrigin: "50% 82%"' in preview_tsx
    # Per-word transforms must never apply translateY vertical shifts
    assert "el.style.transform = `translateY(" not in ograf_js
    assert 'el.style.transform = "translateY(' not in ograf_js
    assert "transform: `translateY(${liftY" not in preview_tsx

