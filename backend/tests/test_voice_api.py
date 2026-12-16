"""FastAPI endpoint tests for /api/voice/* (Tab 5: Voice Enhancer)."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def _make_wav_bytes(duration_sec: float = 1.2, sample_rate: int = 48000) -> bytes:
    import io

    n = int(duration_sec * sample_rate)
    frames = bytearray()
    for i in range(n):
        t = i / sample_rate
        s = 0.08 * math.sin(2.0 * math.pi * 220.0 * t) + 0.02 * math.sin(2.0 * math.pi * 3200.0 * t)
        frames.extend(struct.pack("<h", int(max(-0.99, min(0.99, s)) * 32767)))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def test_list_presets_endpoint():
    client = TestClient(app)
    res = client.get("/api/voice/presets")
    assert res.status_code == 200
    presets = res.json()
    ids = {p["id"] for p in presets}
    assert {"studio_5k_mic", "crisp_youtube", "warm_podcast", "phone_rescue", "eq_only_manual_noise"} <= ids


def test_upload_process_and_stream_voice_audio():
    client = TestClient(app)
    wav_bytes = _make_wav_bytes()

    up = client.post(
        "/api/voice/upload",
        files={"file": ("voiceover.wav", wav_bytes, "audio/wav")},
    )
    assert up.status_code == 200
    up_data = up.json()
    job_id = up_data["job_id"]
    raw_path = up_data["raw_wav_path"]
    assert Path(raw_path).is_file()

    proc = client.post(
        "/api/voice/process",
        json={
            "job_id": job_id,
            "raw_wav_path": raw_path,
            "settings": {
                "preset": "studio_5k_mic",
                "denoise_enabled": False,
                "noise_gate_enabled": False,
                "bass_gain_db": 4.0,
                "mud_cut_db": -3.0,
                "presence_gain_db": 4.0,
                "treble_gain_db": 2.0,
                "custom_bands": [{"freq_hz": 5000.0, "gain_db": 2.0, "q": 1.5}],
                "normalize_enabled": True,
                "target_lufs": -14.0,
            },
            "dispatch_to_resolve": False,
        },
    )
    assert proc.status_code == 200
    proc_data = proc.json()
    assert "afftdn" not in proc_data["filter_chain"]
    assert "equalizer=f=5000.0" in proc_data["filter_chain"]
    assert proc_data["sample_rate"] == 48000
    assert proc_data["bit_depth"] == 24
    assert Path(proc_data["output_wav_path"]).is_file()

    raw_stream = client.get(f"/api/voice/audio/{job_id}/raw")
    assert raw_stream.status_code == 200
    enh_stream = client.get(f"/api/voice/audio/{job_id}/enhanced")
    assert enh_stream.status_code == 200


def test_voice_process_defaults_to_in_place_original_track_a1():
    client = TestClient(app)
    wav_bytes = _make_wav_bytes()

    up = client.post(
        "/api/voice/upload",
        files={"file": ("voice_a1.wav", wav_bytes, "audio/wav")},
    )
    assert up.status_code == 200
    up_data = up.json()

    proc = client.post(
        "/api/voice/process",
        json={
            "job_id": up_data["job_id"],
            "raw_wav_path": up_data["raw_wav_path"],
            "dispatch_to_resolve": False,
        },
    )
    assert proc.status_code == 200
    rp = proc.json()["resolve_payload"]
    assert rp["sourceTrackIndex"] == 1
    assert rp["trackIndex"] == 1
    assert rp["replaceOriginalInPlace"] is True
    assert rp["muteOriginalTrack"] is False
    assert rp["offsetSec"] == 0.0


def test_voice_process_in_place_on_a1_to_a4_and_mark_in_out_offset():
    client = TestClient(app)
    wav_bytes = _make_wav_bytes()

    up = client.post(
        "/api/voice/upload",
        files={"file": ("voice_tracks.wav", wav_bytes, "audio/wav")},
    )
    assert up.status_code == 200
    up_data = up.json()

    for track in (1, 2, 3, 4):
        proc = client.post(
            "/api/voice/process",
            json={
                "job_id": up_data["job_id"],
                "raw_wav_path": up_data["raw_wav_path"],
                "source_audio_track": track,
                "track_index": track,
                "mute_original_track": True,
                "use_mark_in_out": True,
                "mark_in_sec": 12.5,
                "mark_out_sec": 18.0,
                "dispatch_to_resolve": False,
            },
        )
        assert proc.status_code == 200
        rp = proc.json()["resolve_payload"]
        assert rp["sourceTrackIndex"] == track
        assert rp["trackIndex"] == track
        assert rp["replaceOriginalInPlace"] is True
        # Never mute the track we are replacing in-place
        assert rp["muteOriginalTrack"] is False
        assert rp["offsetSec"] == 12.5


def test_lua_handle_apply_voice_allows_a1_and_unlinks_video_before_delete():
    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    lua_src = lua_path.read_text(encoding="utf-8")
    start = lua_src.index("local function handle_apply_voice(payload)")
    end = lua_src.index("local function handle_get_audio_track_snapshot", start)
    fn_src = lua_src[start:end]

    # Must allow A1 (no math.max(2, ...))
    assert "math.max(1, math.floor(safe_num(payload.trackIndex, 1)))" in fn_src
    assert "math.max(2," not in fn_src
    # Must support in-place replacement and unlink video clips before deleting original audio
    assert "replaceOriginalInPlace" in fn_src
    assert "GetLinkedItems" in fn_src
    assert "SetClipsLinked" in fn_src
    assert "_append_audio_wav_safe" in fn_src
    assert "replaced_in_place = in_place_original" in fn_src

