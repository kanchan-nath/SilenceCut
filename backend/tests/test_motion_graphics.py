"""Unit and API tests for SilenceCut Motion Graphics & Eclipse Pipeline (Features 13, 14, 15)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.motion_presets import generate_plan_js, plan_motion_slots, words_from_script
from app.core.motion_renderer import render_motion_plan, verify_clip_keyframe_zero
from app.core.motion_schemas import MotionWord
from app.main import app


def _sample_words() -> list[MotionWord]:
    return [
        MotionWord(word="Stop", start=0.0, end=0.35),
        MotionWord(word="wasting", start=0.36, end=0.78),
        MotionWord(word="hours", start=0.80, end=1.18),
        MotionWord(word="editing", start=1.20, end=1.62),
        MotionWord(word="manual", start=1.64, end=2.05),
        MotionWord(word="B-roll", start=2.08, end=2.55),
        MotionWord(word="inside", start=2.58, end=2.95),
        MotionWord(word="Resolve", start=2.98, end=3.45),
    ]


def _parse_plan_js(plan_js: str) -> dict:
    assert plan_js.startswith("export const PLAN = ")
    raw_json = plan_js[len("export const PLAN = ") :].strip()
    if raw_json.endswith(";"):
        raw_json = raw_json[:-1]
    return json.loads(raw_json)


def test_all_three_presets_generate_valid_plan_js() -> None:
    words = _sample_words()
    for style in ("kinetic", "motion_graphics", "eclipse"):
        slots = plan_motion_slots(
            words,
            style=style,  # type: ignore[arg-type]
            theme="auto",
            density="dense",
            total_duration_sec=3.5,
        )
        assert len(slots) >= 1
        plan_js = generate_plan_js(
            slots,
            style=style,  # type: ignore[arg-type]
            aspect_ratio="9:16",
            fps=30,
        )
        parsed = _parse_plan_js(plan_js)
        assert parsed["style"] == style
        assert parsed["width"] == 1080
        assert parsed["height"] == 1920
        assert parsed["fps"] == 30
        assert parsed["dur"] >= 1.0
        assert len(parsed["scenes"]) == len(slots)

        first_scene = parsed["scenes"][0]
        assert first_scene["world"] in ("light", "dark")
        assert len(first_scene["type"]) >= 1
        assert len(first_scene["type"][0]["lines"]) >= 1

        if style == "motion_graphics":
            kinds = {layer["k"] for layer in first_scene["layers"]}
            assert "solid" in kinds
            assert "html" in kinds
        elif style == "eclipse":
            last_scene = parsed["scenes"][-1]
            last_kinds = {layer["k"] for layer in last_scene["layers"]}
            assert "eclipse" in last_kinds


def test_render_3sec_mp4_with_frame_zero_keyframe(tmp_path: Path) -> None:
    words = words_from_script("SilenceCut renders crisp 30fps motion graphics", total_duration_sec=3.0)
    slots = plan_motion_slots(words, style="kinetic", theme="dark", density="dense", total_duration_sec=3.0)
    plan_js = generate_plan_js(slots, style="kinetic", aspect_ratio="9:16", fps=30)

    result = render_motion_plan(
        plan_js=plan_js,
        slots=slots,
        style="kinetic",
        aspect_ratio="9:16",
        fps=30,
        job_id="test_motion_3s",
        render_engine="ffmpeg_fast",
        project_name="UnitTestProject",
        media_root=tmp_path,
    )

    assert result.renderer_used == "ffmpeg_fast"
    assert len(result.clips) == len(slots)
    clip_path = Path(result.clips[0].file_path)
    assert clip_path.is_file()
    assert clip_path.stat().st_size > 2048
    assert result.clips[0].width == 1080
    assert result.clips[0].height == 1920
    assert result.clips[0].fps == 30.0
    assert verify_clip_keyframe_zero(clip_path) is True
    assert result.clips[0].keyframe_at_zero is True


def test_motion_api_plan_and_render_endpoints(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SILENCECUT_MEDIA_ROOT", str(tmp_path))
    client = TestClient(app)

    plan_resp = client.post(
        "/api/motion/plan",
        json={
            "style": "eclipse",
            "theme": "auto",
            "density": "balanced",
            "aspect_ratio": "9:16",
            "source_mode": "script",
            "script_text": "One click turns your Resolve timeline into Swiss motion posters",
            "total_duration_sec": 3.0,
        },
    )
    assert plan_resp.status_code == 200, plan_resp.text
    plan_data = plan_resp.json()
    assert plan_data["style"] == "eclipse"
    assert plan_data["width"] == 1080
    assert plan_data["height"] == 1920
    assert len(plan_data["slots"]) >= 1
    assert "export const PLAN =" in plan_data["plan_js"]

    render_resp = client.post(
        "/api/motion/render-and-apply",
        json={
            "style": "eclipse",
            "theme": "auto",
            "density": "balanced",
            "aspect_ratio": "9:16",
            "source_mode": "script",
            "slots": plan_data["slots"],
            "plan_js": plan_data["plan_js"],
            "apply_to_resolve": False,
            "render_engine": "ffmpeg_fast",
        },
    )
    assert render_resp.status_code == 200, render_resp.text
    render_data = render_resp.json()
    assert render_data["dispatched"] is False
    assert len(render_data["clips"]) == len(plan_data["slots"])
    first_clip = render_data["clips"][0]
    assert Path(first_clip["file_path"]).is_file()
    assert first_clip["keyframe_at_zero"] is True

    # Preview route should stream the rendered MP4
    preview_resp = client.get(first_clip["preview_url"])
    assert preview_resp.status_code == 200
    assert preview_resp.headers["content-type"].startswith("video/mp4")


def test_mcp_generate_motion_broll_tool() -> None:
    from app.mcp_server import SilenceCutMCPServer

    class _StubClient:
        def __init__(self) -> None:
            self.last_path = ""
            self.last_payload: dict = {}

        def post(self, path: str, payload: dict | None = None, timeout_sec: float | None = None) -> dict:
            self.last_path = path
            self.last_payload = payload or {}
            return {
                "job_id": "motion_eclipse_abc123",
                "style": "eclipse",
                "renderer_used": "hyperframes",
                "output_dir": "/tmp/motion_broll",
                "clips": [
                    {
                        "id": "eclipse_01",
                        "start_sec": 0.0,
                        "end_sec": 3.0,
                        "file_path": "/tmp/01_eclipse_01.mp4",
                        "keyframe_at_zero": True,
                    }
                ],
                "dispatched": True,
                "bridge_result": {"placed_clips": 1},
                "warnings": [],
            }

    stub = _StubClient()
    server = SilenceCutMCPServer(client=stub)  # type: ignore[arg-type]
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "silencecut_generate_motion_broll",
                "arguments": {
                    "style": "eclipse",
                    "density": "balanced",
                    "track_index": 2,
                    "apply": True,
                },
            },
        }
    )
    assert resp is not None
    assert resp["result"]["isError"] is False
    data = json.loads(resp["result"]["content"][0]["text"])
    assert stub.last_path == "/api/motion/render-and-apply"
    assert stub.last_payload["style"] == "eclipse"
    assert stub.last_payload["video_track_index"] == 2
    assert stub.last_payload["apply_to_resolve"] is True
    assert data["dispatched"] is True
    assert data["clip_count"] == 1


def test_timeline_snapshot_includes_audio_items_and_fallback(monkeypatch) -> None:
    from app.api import routes as api_routes

    async def _fake_bridge(action: str, payload=None, timeout_sec: float = 30.0):
        if action == "get_timeline_snapshot":
            # Simulate an older Lua script without audio_items to verify fallback merge
            return {
                "project_name": "DemoProj",
                "timeline_name": "Short 01",
                "timeline_fps": 30.0,
                "items": [
                    {
                        "clip_index": 0,
                        "media_pool_item_id": "v1",
                        "name": "Animated_macOS_Tahoe_wallpaper.mp4",
                        "file_path": "/tmp/wallpaper.mp4",
                        "tl_start": 0.0,
                        "tl_end": 33.87,
                        "src_start_frame": 0,
                        "src_end_frame": 1016,
                        "clip_fps": 30.0,
                    }
                ],
            }
        if action == "get_all_audio_tracks_snapshot":
            return {
                "project_name": "DemoProj",
                "timeline_name": "Short 01",
                "timeline_fps": 30.0,
                "audio_track_count": 1,
                "tracks": [
                    {
                        "track_index": 1,
                        "track_name": "Audio 1",
                        "enabled": True,
                        "items": [
                            {
                                "clip_index": 0,
                                "media_pool_item_id": "a1",
                                "name": "voiceover.wav",
                                "file_path": "/tmp/voiceover.wav",
                                "tl_start": 0.0,
                                "tl_end": 33.87,
                                "src_start_frame": 0,
                                "src_end_frame": 0,
                                "clip_fps": 30.0,
                            }
                        ],
                    }
                ],
            }
        raise AssertionError(f"Unexpected action: {action}")

    monkeypatch.setattr(api_routes.bridge_manager, "execute_command", _fake_bridge)
    client = TestClient(app)
    resp = client.get("/api/timeline/snapshot")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data["items"]) == 1
    assert data["audio_track_count"] == 1
    assert len(data["audio_items"]) == 1
    assert data["audio_items"][0]["track_index"] == 1
    assert data["audio_items"][0]["name"] == "voiceover.wav"
    assert data["audio_items"][0]["tl_end"] == 33.87


def test_transcribe_endpoint_and_full_timeline_motion_broll(tmp_path: Path, monkeypatch) -> None:
    import numpy as np
    from app.core import timeline_asr
    from app.core.ffmpeg_io import write_wav_16k_mono
    from app.models.schemas import WordTiming
    from app.mcp_server import SilenceCutMCPServer

    # Create a real 33.87s mono WAV file for Audio Track 1
    voice_wav = tmp_path / "voiceover_full.wav"
    samples = np.zeros(int(round(33.87 * 16000)), dtype=np.float32)
    write_wav_16k_mono(voice_wav, samples, 16000)

    async def _fake_bridge(action: str, payload=None, timeout_sec: float = 30.0):
        if action == "get_audio_track_snapshot":
            assert payload == {"track_index": 1}
            return {
                "project_name": "DemoProj",
                "timeline_name": "Full 33s Short",
                "timeline_fps": 30.0,
                "track_index": 1,
                "audio_track_count": 1,
                "items": [
                    {
                        "clip_index": 0,
                        "media_pool_item_id": "a1",
                        "name": "voiceover_full.wav",
                        "file_path": str(voice_wav),
                        "tl_start": 0.0,
                        "tl_end": 33.87,
                        # Pure-audio clips in Resolve often report src_end_frame=0
                        "src_start_frame": 0,
                        "src_end_frame": 0,
                        "clip_fps": 30.0,
                    }
                ],
            }
        raise AssertionError(f"Unexpected bridge action: {action}")

    # Synthesize realistic Whisper word timings across the full 33.87s timeline
    fake_words = [
        WordTiming(
            text=f"word{i}",
            start_ms=int(i * 420),
            end_ms=int(i * 420 + 360),
        )
        for i in range(80)  # 0.0s .. 33.54s
    ]

    def _fake_whisper(wav_path, model_key, language, offset_ms, initial_prompt=None, low_power=False):
        assert Path(wav_path).is_file()
        return fake_words, model_key, "mlx-community/whisper-small", "en", None

    monkeypatch.setattr(timeline_asr.bridge_manager, "execute_command", _fake_bridge)
    monkeypatch.setattr(timeline_asr, "transcribe_wav_local", _fake_whisper)

    client = TestClient(app)

    # 1. Standalone POST /api/transcribe returns full transcript + words + duration_sec
    tr_resp = client.post("/api/transcribe", json={"audio_track_index": 1})
    assert tr_resp.status_code == 200, tr_resp.text
    tr_data = tr_resp.json()
    assert abs(tr_data["duration_sec"] - 33.87) < 0.05
    assert len(tr_data["words"]) == 80
    assert tr_data["words"][0]["word"] == "word0"
    assert tr_data["words"][-1]["end"] > 33.0
    assert "word0" in tr_data["text"] and "word79" in tr_data["text"]

    # 2. All 3 motion styles generate full-timeline B-roll slots (NOT just 1 clip!)
    for style in ("kinetic", "motion_graphics", "eclipse"):
        plan_resp = client.post(
            "/api/motion/plan",
            json={
                "style": style,
                "density": "balanced",
                "source_mode": "resolve_timeline",
                "audio_track_index": 1,
            },
        )
        assert plan_resp.status_code == 200, plan_resp.text
        plan_data = plan_resp.json()
        assert abs(plan_data["total_duration_sec"] - 33.87) < 0.1
        assert len(plan_data["slots"]) >= 6, f"{style} should cover full 33.87s timeline"
        assert plan_data["slots"][0]["start_sec"] < 1.0
        assert plan_data["slots"][-1]["end_sec"] > 28.0

    # 3. MCP tool silencecut_transcribe routes cleanly to /api/transcribe
    class _StubClient:
        def __init__(self) -> None:
            self.last_path = ""
            self.last_payload: dict = {}

        def post(self, path: str, payload: dict | None = None, timeout_sec: float | None = None) -> dict:
            self.last_path = path
            self.last_payload = payload or {}
            return {
                "text": "hello world",
                "words": [{"word": "hello", "start": 0.12, "end": 0.45}],
                "duration_sec": 33.87,
            }

    stub = _StubClient()
    server = SilenceCutMCPServer(client=stub)  # type: ignore[arg-type]
    mcp_resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 101,
            "method": "tools/call",
            "params": {
                "name": "silencecut_transcribe",
                "arguments": {"audio_track_index": 1},
            },
        }
    )
    assert mcp_resp is not None
    assert mcp_resp["result"]["isError"] is False
    parsed = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert stub.last_path == "/api/transcribe"
    assert stub.last_payload["audio_track_index"] == 1
    assert parsed["duration_sec"] == 33.87
    assert parsed["text"] == "hello world"


