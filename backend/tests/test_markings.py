"""End-to-end and unit tests for Tab 6 (Hand-Drawn Markings — 60 fps Muxed ProRes 4444 + Scratch SFX)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.markings_audio import AUDIO_SAMPLE_RATE, synthesize_scratch_samples, write_scratch_wav
from app.core.markings_engine import (
    compute_settings_hash,
    generate_stroke_points,
    probe_mov_metadata,
    render_marking_mov,
    resolve_timing_breakdown,
)
from app.core.markings_schemas import MarkingRenderSettings
from app.main import app


def test_proportional_speed_scales_draw_duration():
    fast = MarkingRenderSettings(total_duration_sec=1.2, proportional_speed=True)
    slow = MarkingRenderSettings(total_duration_sec=5.0, proportional_speed=True)

    fast_total, fast_draw, _, _ = resolve_timing_breakdown(fast)
    slow_total, slow_draw, _, _ = resolve_timing_breakdown(slow)

    assert fast_total == pytest.approx(1.2, abs=1e-3)
    assert slow_total == pytest.approx(5.0, abs=1e-3)
    assert fast_draw < slow_draw
    assert slow_draw / fast_draw == pytest.approx(5.0 / 1.2, rel=0.02)


def test_custom_split_timing_respects_manual_sliders():
    cfg = MarkingRenderSettings(
        proportional_speed=False,
        draw_duration_sec=0.55,
        hold_duration_sec=3.2,
        fade_out_sec=0.35,
    )
    total, draw, hold, fade = resolve_timing_breakdown(cfg)
    assert draw == pytest.approx(0.55, abs=1e-3)
    assert hold == pytest.approx(3.2, abs=1e-3)
    assert fade == pytest.approx(0.35, abs=1e-3)
    assert total == pytest.approx(4.1, abs=1e-3)


@pytest.mark.parametrize(
    "style",
    ["double_ellipse", "single_ellipse", "highlighter_box", "underline_swoosh"],
)
def test_stroke_points_stay_within_canvas(style: str):
    x, y, p = generate_stroke_points(style, width=1920, height=1080, seed=42, num_samples=400)
    assert x.size == 400
    assert np.all((x >= 20) & (x <= 1900))
    assert np.all((y >= 20) & (y <= 1060))
    assert np.all((p >= 0.0) & (p <= 1.05))
    assert float(np.max(p)) > 0.5


@pytest.mark.parametrize("sfx", ["felt_marker", "ballpoint_pen", "chalk_pencil"])
def test_scratch_audio_synced_to_draw_phase(sfx: str, tmp_path: Path):
    draw_sec = 0.8
    total_sec = 2.4
    samples = synthesize_scratch_samples(
        scratch_sound=sfx,
        draw_duration_sec=draw_sec,
        total_duration_sec=total_sec,
        volume_db=-6.0,
    )
    assert samples.shape == (int(round(total_sec * AUDIO_SAMPLE_RATE)), 2)

    draw_end = int(round(draw_sec * AUDIO_SAMPLE_RATE))
    draw_mono = samples[:draw_end].mean(axis=1)
    draw_rms = float(np.sqrt(np.mean(draw_mono ** 2)))
    hold_rms = float(np.sqrt(np.mean(samples[draw_end + 100 :] ** 2)))
    assert draw_rms > 0.02
    assert hold_rms < 1e-6
    assert float(np.max(np.abs(samples))) <= 0.99

    # Verify strictly one-way low -> high -> low arch (no double-hump or repetition)
    bins = np.array_split(draw_mono, 5)
    rms_bins = [float(np.sqrt(np.mean(b ** 2))) for b in bins]
    assert rms_bins[2] > rms_bins[0] * 1.45, f"Expected middle peak > start: {rms_bins}"
    assert rms_bins[2] > rms_bins[4] * 1.45, f"Expected middle peak > end: {rms_bins}"
    assert rms_bins[0] < rms_bins[1] <= rms_bins[2] * 1.08
    assert rms_bins[4] < rms_bins[3] <= rms_bins[2] * 1.08

    wav_out = tmp_path / f"{sfx}.wav"
    write_scratch_wav(
        wav_out,
        scratch_sound=sfx,
        draw_duration_sec=draw_sec,
        total_duration_sec=total_sec,
    )
    with wave.open(str(wav_out), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == AUDIO_SAMPLE_RATE
        assert wf.getsampwidth() == 2


def test_silent_scratch_audio_is_all_zeros():
    samples = synthesize_scratch_samples(
        scratch_sound="none",
        draw_duration_sec=0.5,
        total_duration_sec=1.5,
    )
    assert float(np.max(np.abs(samples))) == 0.0


def test_real_prores_4444_alpha_and_audio_render_and_cache(tmp_path: Path):
    settings = MarkingRenderSettings(
        style="double_ellipse",
        color_hex="#FF1E1E",
        stroke_width=14.0,
        total_duration_sec=1.2,
        proportional_speed=True,
        fps=60,
        resolution="720p",
        scratch_sound="felt_marker",
        scratch_volume_db=-8.0,
        seed=42,
    )
    res1 = render_marking_mov(settings, cache_dir=tmp_path)
    assert res1.cached is False
    assert Path(res1.mov_path).is_file()
    assert res1.codec_name == "prores"
    assert res1.has_alpha is True
    assert res1.has_audio is True
    assert res1.width == 1280
    assert res1.height == 720
    assert res1.fps == 60
    assert res1.duration_sec == pytest.approx(1.2, abs=0.1)

    meta = probe_mov_metadata(res1.mov_path)
    assert meta["codec_name"] == "prores"
    assert meta["has_alpha"] is True
    assert meta["has_audio"] is True
    assert meta["audio_codec"] == "pcm_s24le"

    # Second render with identical settings must hit cache immediately
    res2 = render_marking_mov(settings, cache_dir=tmp_path)
    assert res2.cached is True
    assert res2.mov_path == res1.mov_path

    # Changing color produces a distinct cache key
    alt = settings.model_copy(update={"color_hex": "#FFFFFF"})
    assert compute_settings_hash(alt) != compute_settings_hash(settings)


def test_markings_api_endpoints():
    client = TestClient(app)

    r_presets = client.get("/api/markings/presets")
    assert r_presets.status_code == 200
    body = r_presets.json()
    assert len(body["styles"]) == 4
    assert len(body["scratch_sounds"]) == 4
    assert len(body["colors"]) >= 5

    r_ph = client.get("/api/markings/playhead")
    assert r_ph.status_code == 200
    assert "connected" in r_ph.json()

    r_audio = client.post(
        "/api/markings/preview-audio",
        json={
            "scratch_sound": "felt_marker",
            "draw_duration_sec": 0.6,
            "total_duration_sec": 1.5,
            "scratch_volume_db": -8.0,
            "style": "double_ellipse",
            "seed": 42,
        },
    )
    assert r_audio.status_code == 200
    audio_url = r_audio.json()["audio_url"]
    r_wav = client.get(audio_url)
    assert r_wav.status_code == 200
    assert r_wav.headers["content-type"].startswith("audio/")

    r_render = client.post(
        "/api/markings/render",
        json={
            "settings": {
                "style": "double_ellipse",
                "color_hex": "#FF1E1E",
                "total_duration_sec": 1.0,
                "proportional_speed": True,
                "fps": 60,
                "resolution": "720p",
                "scratch_sound": "felt_marker",
            },
            "dispatch_to_resolve": False,
        },
    )
    assert r_render.status_code == 200
    render_data = r_render.json()
    assert render_data["has_alpha"] is True
    assert render_data["has_audio"] is True
    assert render_data["codec_name"] == "prores"

    r_dl = client.get(render_data["download_url"])
    assert r_dl.status_code == 200
    assert len(r_dl.content) > 1024
