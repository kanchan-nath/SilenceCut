"""Tests for automatic voice profiling, Audacity-class DSP chain, API & MCP routing."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.voice_enhancer import VoiceEnhanceSettings, build_voice_filter_chain, enhance_voice_audio
from app.core.voice_profiler import compute_auto_voice_settings, profile_voice_wav
from app.main import app
from app.mcp_server import SilenceCutMCPServer


def _save_mono_wav(path: Path, samples: np.ndarray, sr: int = 48000) -> Path:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def _make_voice_signal(
    duration_sec: float = 2.0,
    sr: int = 48000,
    f0_hz: float = 150.0,
    hum_hz: float = 0.0,
    hum_amp: float = 0.0,
    mud_amp: float = 0.05,
    sib_amp: float = 0.02,
    noise_amp: float = 0.008,
    clip_boost: float = 1.0,
    add_clicks: int = 0,
) -> np.ndarray:
    rng = np.random.default_rng(42)
    n = int(duration_sec * sr)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = rng.normal(0.0, noise_amp, size=n).astype(np.float32)

    # Voiced segment 0.25s .. 1.55s
    voiced = (t >= 0.25) & (t <= 1.55)
    tv = t[voiced]
    env = np.sin(math.pi * (tv - 0.25) / 1.30).astype(np.float32)
    speech = (
        0.18 * np.sin(2.0 * math.pi * f0_hz * tv)
        + mud_amp * np.sin(2.0 * math.pi * 300.0 * tv)
        + 0.10 * np.sin(2.0 * math.pi * 1000.0 * tv)
        + 0.05 * np.sin(2.0 * math.pi * 3500.0 * tv)
        + sib_amp * np.sin(2.0 * math.pi * 7000.0 * tv)
    ) * env
    sig[voiced] += speech

    if hum_hz > 0.0 and hum_amp > 0.0:
        sig += (hum_amp * np.sin(2.0 * math.pi * hum_hz * t)).astype(np.float32)

    sig *= clip_boost

    if add_clicks > 0:
        for k in range(add_clicks):
            idx = int((0.35 + k * 0.12) * sr)
            if 2 < idx < n - 2:
                sig[idx] = 0.85
                sig[idx + 1] = -0.80

    return sig


def test_profiler_detects_50hz_hum_clipping_and_clicks(tmp_path: Path):
    sig = _make_voice_signal(
        f0_hz=145.0,
        hum_hz=50.0,
        hum_amp=0.06,
        clip_boost=4.5,
        add_clicks=8,
    )
    wav_path = _save_mono_wav(tmp_path / "hum_clip_click.wav", sig)

    profile = profile_voice_wav(wav_path)
    assert profile.detected_hum_hz == 50
    assert profile.hum_prominence_db >= 9.0
    assert profile.clipped_sample_count >= 12
    assert profile.click_spike_count >= 4

    settings, fixes = compute_auto_voice_settings(profile)
    assert settings.hum_notch_hz == 50
    assert settings.declip_enabled is True
    assert settings.declick_enabled is True
    assert any("50 Hz" in f for f in fixes)
    assert any("Clip Fix" in f for f in fixes)
    assert any("Click/Pop" in f for f in fixes)


def test_profiler_detects_mud_and_sibilance_and_tunes_eq_and_deesser(tmp_path: Path):
    sig = _make_voice_signal(
        f0_hz=160.0,
        mud_amp=0.35,
        sib_amp=0.22,
        noise_amp=0.002,
    )
    wav_path = _save_mono_wav(tmp_path / "mud_sib.wav", sig)

    profile = profile_voice_wav(wav_path)
    assert profile.mud_ratio_db > 4.5
    assert profile.sibilance_ratio_db > -7.0

    settings, fixes = compute_auto_voice_settings(profile)
    assert settings.mud_cut_db <= -2.5
    assert settings.deesser_amount >= 0.45
    assert "250" in settings.graphic_eq_10
    assert len(fixes) >= 3


def test_full_audacity_dsp_filter_chain_renders_clean_24bit_wav(tmp_path: Path):
    sig = _make_voice_signal(f0_hz=150.0, hum_hz=50.0, hum_amp=0.03, add_clicks=5)
    src_wav = _save_mono_wav(tmp_path / "full_dsp_src.wav", sig)
    out_wav = tmp_path / "full_dsp_out.wav"

    settings = VoiceEnhanceSettings(
        declip_enabled=True,
        declick_enabled=True,
        declick_threshold=2.2,
        hum_notch_hz=50,
        denoise_enabled=True,
        denoise_strength_db=10.0,
        noise_gate_enabled=True,
        highpass_hz=85.0,
        lowpass_hz=16000.0,
        graphic_eq_10={"125": 2.0, "250": -2.5, "4000": 2.0, "8000": 1.5},
        speech_leveler_enabled=True,
        speech_leveler_expansion=3.5,
        deesser_enabled=True,
        deesser_amount=0.45,
        compressor_enabled=True,
        multiband_enabled=True,
        studio_reverb_amount=0.10,
        fade_in_sec=0.05,
        fade_out_sec=0.05,
        normalize_enabled=True,
        limiter_enabled=True,
        target_lufs=-14.0,
    )
    chain = build_voice_filter_chain(settings, duration_sec=2.0)
    assert "adeclip" in chain
    assert "adeclick=t=2.2" in chain
    assert "bandreject=f=50" in chain
    assert "bandreject=f=100" in chain
    assert "speechnorm=e=3.5" in chain
    assert "mcompand='" in chain
    assert "aecho=" in chain
    assert "afade=t=in" in chain
    assert "afade=t=out" in chain

    result = enhance_voice_audio(src_wav, out_wav, settings)
    assert out_wav.is_file()
    assert result.sample_rate == 48000
    assert result.bit_depth == 24
    assert result.after_metrics.peak_dbfs <= -0.5


def test_auto_profile_and_auto_master_api_endpoints(tmp_path: Path):
    sig = _make_voice_signal(f0_hz=155.0, hum_hz=50.0, hum_amp=0.04)
    src_wav = _save_mono_wav(tmp_path / "api_voice.wav", sig)

    client = TestClient(app)
    prof_res = client.post(
        "/api/voice/auto-profile",
        json={"raw_wav_path": str(src_wav), "base_preset": "studio_5k_mic"},
    )
    assert prof_res.status_code == 200
    prof_data = prof_res.json()
    assert prof_data["profile"]["detected_hum_hz"] == 50
    assert prof_data["recommended_settings"]["hum_notch_hz"] == 50
    assert len(prof_data["applied_fixes"]) >= 2

    proc_res = client.post(
        "/api/voice/process",
        json={
            "job_id": "auto_master_test",
            "raw_wav_path": str(src_wav),
            "auto_master": True,
            "dispatch_to_resolve": False,
        },
    )
    assert proc_res.status_code == 200
    proc_data = proc_res.json()
    assert proc_data["auto_profile"]["detected_hum_hz"] == 50
    assert "bandreject=f=50" in proc_data["filter_chain"]
    assert Path(proc_data["output_wav_path"]).is_file()


def test_mcp_master_voice_tool_routing():
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    class FakeClient:
        def get(self, path: str, timeout_sec: float | None = None) -> Any:
            calls.append(("GET", path, None))
            return {}

        def post(self, path: str, payload: dict[str, Any] | None = None, timeout_sec: float | None = None) -> Any:
            calls.append(("POST", path, payload))
            if path == "/api/voice/extract-source":
                return {"job_id": "v123", "raw_wav_path": "/tmp/raw.wav", "filename": "TL A1", "metrics": {}}
            if path == "/api/voice/auto-profile":
                return {"profile": {"detected_hum_hz": 50}, "recommended_settings": {}, "applied_fixes": ["50Hz notch"]}
            if path == "/api/voice/process":
                return {
                    "output_wav_path": "/tmp/out.wav",
                    "before_metrics": {},
                    "after_metrics": {"integrated_lufs": -14.0},
                    "auto_profile": {"detected_hum_hz": 50},
                    "applied_fixes": ["50Hz notch"],
                    "dispatched": True,
                    "bridge_result": {"placed": True},
                }
            return {}

    srv = SilenceCutMCPServer(client=FakeClient())  # type: ignore[arg-type]
    # Dry-run profile
    res_dry = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "silencecut_master_voice", "arguments": {"apply": False, "source_audio_track": 1}},
    })
    assert res_dry is not None and res_dry["result"]["isError"] is False
    # Full apply
    res_apply = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "silencecut_master_voice", "arguments": {"apply": True, "source_audio_track": 1, "target_audio_track": 2}},
    })
    assert res_apply is not None and res_apply["result"]["isError"] is False
    paths = [c[1] for c in calls]
    assert "/api/voice/extract-source" in paths
    assert "/api/voice/auto-profile" in paths
    assert "/api/voice/process" in paths
