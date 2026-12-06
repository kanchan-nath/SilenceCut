"""Comprehensive unit & API tests for Tab 8 (Audio Effects — Fairlight-Style DSP)."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.audio_fx_routes import router as audio_fx_router
from app.core.audio_fx_engine import (
    AUDIO_FX_PRESETS,
    apply_audio_fx_to_wav,
    build_audio_fx_chain,
    build_single_fx_filter,
    measure_wav_rms_dbfs,
)
from app.core.audio_fx_schemas import AudioFxChainSettingsModel, AudioFxStepModel

app = FastAPI()
app.include_router(audio_fx_router)


def _write_synthetic_wav(path: Path, duration_sec: float = 1.0, freq_hz: float = 440.0, sr: int = 48000) -> Path:
    n = int(round(duration_sec * sr))
    frames = bytearray()
    for i in range(n):
        t = i / float(sr)
        # Rich multi-harmonic tone so bandpass / lowpass / bitcrush effects have measurable content
        val = 0.35 * math.sin(2.0 * math.pi * freq_hz * t) + 0.15 * math.sin(2.0 * math.pi * 4200.0 * t)
        s = max(-32768, min(32767, int(round(val * 32767.0))))
        frames.extend(struct.pack("<hh", s, s))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))
    return path


@pytest.mark.parametrize("preset", AUDIO_FX_PRESETS, ids=lambda p: p.id)
def test_every_audio_fx_preset_builds_valid_filter_and_renders_wav(tmp_path: Path, preset):
    """Every built-in preset must produce a non-empty FFmpeg chain and decode cleanly to 24-bit WAV."""
    src_wav = _write_synthetic_wav(tmp_path / "input.wav", duration_sec=0.8)
    out_wav = tmp_path / f"out_{preset.id}.wav"

    settings = AudioFxChainSettingsModel(
        preset_id=preset.id,
        steps=[preset.default_step],
        fade_in_ms=15.0,
        fade_out_ms=15.0,
        output_gain_db=0.0,
    )
    single_filter = build_single_fx_filter(preset.default_step)
    assert single_filter != ""

    res = apply_audio_fx_to_wav(src_wav, out_wav, settings)
    assert Path(res.output_wav_path).is_file()
    assert res.duration_sec == pytest.approx(0.8, abs=0.15)
    assert res.rms_after_db > -60.0

    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getframerate() == 48000
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 3  # 24-bit PCM


def test_stacked_fx_chain_ordering_and_edge_fades(tmp_path: Path):
    """Stacking 3 FX slots preserves order, applies edge fades, and appends safety limiter."""
    settings = AudioFxChainSettingsModel(
        preset_id="custom_stack",
        steps=[
            AudioFxStepModel(effect_id="telephone", intensity=0.8),
            AudioFxStepModel(effect_id="echo_slapback", delay_ms=180.0, decay=0.4),
            AudioFxStepModel(effect_id="pitch_shift", semitones=-4.0),
        ],
        fade_in_ms=25.0,
        fade_out_ms=30.0,
        output_gain_db=-1.5,
    )
    chain = build_audio_fx_chain(settings, duration_sec=2.0)
    assert "highpass=" in chain
    assert "aecho=" in chain
    assert "asetrate=" in chain
    assert "volume=-1.5dB" in chain
    assert "afade=t=in:st=0:d=0.0250" in chain
    assert "afade=t=out:st=1.9700:d=0.0300" in chain
    assert chain.endswith("alimiter=limit=0.944:attack=5:release=50")

    src_wav = _write_synthetic_wav(tmp_path / "stack_in.wav", duration_sec=1.0)
    out_wav = tmp_path / "stack_out.wav"
    res = apply_audio_fx_to_wav(src_wav, out_wav, settings)
    assert Path(res.output_wav_path).is_file()
    rms, dur = measure_wav_rms_dbfs(out_wav)
    assert rms > -55.0
    assert dur == pytest.approx(1.0, abs=0.15)


def test_audio_fx_api_presets_and_file_processing(tmp_path: Path):
    """FastAPI /api/audio-fx/presets and /api/audio-fx/process (local file mode) work end-to-end."""
    client = TestClient(app)

    r_presets = client.get("/api/audio-fx/presets")
    assert r_presets.status_code == 200
    presets = r_presets.json()
    assert len(presets) == 9
    assert {p["id"] for p in presets} >= {"telephone", "muffled_underwater", "echo_slapback", "digital_glitch"}

    src_wav = _write_synthetic_wav(tmp_path / "api_in.wav", duration_sec=0.6)
    r_proc = client.post(
        "/api/audio-fx/process",
        json={
            "source_mode": "file",
            "file_path": str(src_wav),
            "settings": {
                "preset_id": "muffled_underwater",
                "steps": [{"effect_id": "muffled_underwater", "enabled": True, "intensity": 0.8, "cutoff_hz": 450}],
                "fade_in_ms": 15,
                "fade_out_ms": 15,
                "output_gain_db": 0,
            },
            "dispatch_to_resolve": False,
        },
    )
    assert r_proc.status_code == 200
    data = r_proc.json()
    assert data["dispatched"] is False
    assert len(data["clips"]) == 1
    clip = data["clips"][0]
    assert Path(clip["output_wav_path"]).is_file()

    # Verify browser A/B streaming endpoints serve both processed and original WAVs
    r_fx_wav = client.get(clip["preview_url"])
    assert r_fx_wav.status_code == 200
    assert r_fx_wav.headers["content-type"].startswith("audio/wav")

    r_raw_wav = client.get(clip["raw_preview_url"])
    assert r_raw_wav.status_code == 200


def test_audio_fx_api_rejects_empty_steps(tmp_path: Path):
    """Processing with zero enabled FX slots returns HTTP 400."""
    client = TestClient(app)
    src_wav = _write_synthetic_wav(tmp_path / "empty_in.wav", duration_sec=0.4)
    r = client.post(
        "/api/audio-fx/process",
        json={
            "source_mode": "file",
            "file_path": str(src_wav),
            "settings": {"preset_id": "telephone", "steps": []},
            "dispatch_to_resolve": False,
        },
    )
    assert r.status_code == 400
