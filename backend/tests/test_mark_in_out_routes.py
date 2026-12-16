"""Comprehensive integration tests for Mark In/Out range scoping & track selection across all SilenceCut routes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.bridge.manager import bridge_manager
from app.main import app
from app.models.schemas import BridgeRegisterRequest


def _register_bridge(timeline_name: str = "LongVideo_20m", fps: float = 24.0) -> None:
    bridge_manager.reset_for_tests()
    bridge_manager.register(
        BridgeRegisterRequest(
            product="DaVinci Resolve",
            version="21.2.0",
            project_name="LongFormProject",
            timeline_name=timeline_name,
            timeline_fps=fps,
        )
    )


def test_resolve_mark_in_out_endpoint_disconnected_and_connected():
    bridge_manager.reset_for_tests()
    client = TestClient(app)

    r_off = client.get("/api/resolve/mark-in-out")
    assert r_off.status_code == 200
    assert r_off.json()["connected"] is False
    assert r_off.json()["has_mark_in_out"] is False

    _register_bridge()
    with patch.object(
        bridge_manager,
        "execute_command",
        new=AsyncMock(
            return_value={
                "timeline_name": "LongVideo_20m",
                "timeline_fps": 24.0,
                "has_mark_in_out": True,
                "mark_in_sec": 120.0,
                "mark_out_sec": 185.5,
                "video_track_count": 4,
                "audio_track_count": 6,
            }
        ),
    ):
        r_on = client.get("/api/resolve/mark-in-out")
    assert r_on.status_code == 200
    body = r_on.json()
    assert body["connected"] is True
    assert body["has_mark_in_out"] is True
    assert body["mark_in_sec"] == 120.0
    assert body["mark_out_sec"] == 185.5
    assert body["video_track_count"] == 4
    assert body["audio_track_count"] == 6


def test_resolve_mark_in_out_falls_back_to_speed_context_on_older_lua_bridge():
    from app.bridge.manager import BridgeExecutionError

    _register_bridge()
    client = TestClient(app)

    async def fake_exec(action, payload=None, **kwargs):
        if action == "get_mark_in_out":
            raise BridgeExecutionError(
                ".../SilenceCut.lua:6655: Unsupported bridge action: get_mark_in_out"
            )
        if action == "get_speed_context":
            return {
                "project_name": "LongFormProject",
                "timeline_name": "LongVideo_20m",
                "timeline_fps": 24.0,
                "video_track_count": 3,
                "audio_track_count": 5,
                "has_mark_in_out": True,
                "mark_in_sec": 45.0,
                "mark_out_sec": 105.5,
            }
        raise AssertionError(f"Unexpected action: {action}")

    with patch.object(bridge_manager, "execute_command", new=AsyncMock(side_effect=fake_exec)):
        resp = client.get("/api/resolve/mark-in-out")

    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is True
    assert body["has_mark_in_out"] is True
    assert body["mark_in_sec"] == 45.0
    assert body["mark_out_sec"] == 105.5
    assert body["mark_duration_sec"] == 60.5
    assert body["video_track_count"] == 3
    assert body["audio_track_count"] == 5


def test_close_gaps_forwards_track_and_mark_in_out():
    _register_bridge()
    client = TestClient(app)
    lua_res = {
        "project_name": "LongFormProject",
        "timeline_name": "LongVideo_20m",
        "timeline_fps": 24.0,
        "clips_total": 4,
        "stacked_clips": 4,
        "gaps_found": 2,
        "removed_gap_frames": 48,
        "removed_gap_sec": 2.0,
        "already_clean": False,
        "project_saved": True,
    }
    with patch.object(
        bridge_manager, "execute_command", new=AsyncMock(return_value=lua_res)
    ) as mock_exec:
        resp = client.post(
            "/api/silence/close-gaps",
            json={
                "video_track_index": 2,
                "audio_track_index": 3,
                "use_mark_in_out": True,
                "mark_in_sec": 60.0,
                "mark_out_sec": 120.0,
            },
        )
    assert resp.status_code == 200
    mock_exec.assert_awaited_once_with(
        "close_timeline_gaps",
        payload={
            "videoTrackIndex": 2,
            "audioTrackIndex": 3,
            "useMarkInOut": True,
            "markInSec": 60.0,
            "markOutSec": 120.0,
        },
        timeout_sec=120.0,
    )


def test_frame_mask_remove_forwards_mark_in_out_scope():
    _register_bridge()
    client = TestClient(app)
    with patch.object(
        bridge_manager,
        "execute_command",
        new=AsyncMock(return_value={"removed_clips": 2, "total_clips": 2, "errors": []}),
    ) as mock_exec:
        resp = client.post(
            "/api/frame-mask/remove",
            json={
                "track_index": 2,
                "scope": "marked_range",
                "use_mark_in_out": True,
                "mark_in_sec": 30.0,
                "mark_out_sec": 90.0,
            },
        )
    assert resp.status_code == 200
    assert resp.json()["removed_clips"] == 2
    sent_action, sent_payload = mock_exec.await_args.args
    assert sent_action == "remove_frame_mask"
    assert sent_payload["trackIndex"] == 2
    assert sent_payload["scope"] == "marked_range"
    assert sent_payload["useMarkInOut"] is True
    assert sent_payload["markInSec"] == 30.0
    assert sent_payload["markOutSec"] == 90.0


def test_captions_apply_filters_cues_to_mark_in_out():
    _register_bridge()
    client = TestClient(app)
    with patch.object(
        bridge_manager,
        "execute_command",
        new=AsyncMock(return_value={"placed": 1, "timeline_name": "LongVideo_20m"}),
    ) as mock_exec:
        resp = client.post(
            "/api/captions/apply",
            json={
                "cues": [
                    {"index": 1, "start_ms": 5000, "end_ms": 8000, "text": "Before range"},
                    {"index": 2, "start_ms": 25000, "end_ms": 28000, "text": "Inside range"},
                    {"index": 3, "start_ms": 95000, "end_ms": 98000, "text": "After range"},
                ],
                "track_index": 2,
                "use_mark_in_out": True,
                "mark_in_sec": 20.0,
                "mark_out_sec": 50.0,
            },
        )
    assert resp.status_code == 200
    sent_payload = mock_exec.await_args.kwargs.get("payload") or mock_exec.await_args.args[1]
    assert len(sent_payload["cues"]) == 1
    cue_sent = sent_payload["cues"][0]
    assert cue_sent.get("startMs", cue_sent.get("start_ms")) == 25000


def test_audio_fx_clips_filters_by_mark_in_out():
    _register_bridge()
    client = TestClient(app)
    snap = {
        "timeline_name": "LongVideo_20m",
        "timeline_fps": 24.0,
        "track_index": 2,
        "audio_track_count": 4,
        "has_mark_in_out": True,
        "mark_in_sec": 10.0,
        "mark_out_sec": 30.0,
        "items": [
            {"clip_index": 0, "name": "Intro", "file_path": "/a.wav", "tl_start": 0.0, "tl_end": 8.0},
            {"clip_index": 1, "name": "Main", "file_path": "/b.wav", "tl_start": 12.0, "tl_end": 25.0},
            {"clip_index": 2, "name": "Outro", "file_path": "/c.wav", "tl_start": 40.0, "tl_end": 60.0},
        ],
    }
    with patch.object(bridge_manager, "execute_command", new=AsyncMock(return_value=snap)):
        # Default full track -> all 3 clips
        r_full = client.get("/api/audio-fx/clips?track_index=2")
        assert r_full.status_code == 200
        assert len(r_full.json()["clips"]) == 3
        assert r_full.json()["has_mark_in_out"] is True

        # With Mark In/Out enabled -> only clip 1
        r_mark = client.get("/api/audio-fx/clips?track_index=2&use_mark_in_out=true")
        assert r_mark.status_code == 200
        assert [c["name"] for c in r_mark.json()["clips"]] == ["Main"]


def test_transitions_cuts_and_apply_filter_by_mark_in_out():
    _register_bridge()
    client = TestClient(app)
    snap = {
        "timeline_name": "LongVideo_20m",
        "timeline_fps": 24.0,
        "track_index": 1,
        "video_track_count": 3,
        "has_mark_in_out": True,
        "mark_in_sec": 9.0,
        "mark_out_sec": 22.0,
        "items": [
            {"clip_index": 0, "name": "C0", "tl_start": 0.0, "tl_end": 5.0},
            {"clip_index": 1, "name": "C1", "tl_start": 5.0, "tl_end": 15.0},
            {"clip_index": 2, "name": "C2", "tl_start": 15.0, "tl_end": 25.0},
            {"clip_index": 3, "name": "C3", "tl_start": 25.0, "tl_end": 35.0},
        ],
    }
    with patch.object(bridge_manager, "execute_command", new=AsyncMock(return_value=snap)):
        r_full = client.get("/api/transitions/cuts?track_index=1")
        assert r_full.status_code == 200
        assert len(r_full.json()["cuts"]) == 3  # 5s, 15s, 25s

        r_mark = client.get("/api/transitions/cuts?track_index=1&use_mark_in_out=true")
        assert r_mark.status_code == 200
        cuts = r_mark.json()["cuts"]
        assert len(cuts) == 1
        assert cuts[0]["time_sec"] == pytest.approx(15.0, abs=0.1)


def test_sfx_resolve_context_and_plan_filter_by_mark_in_out():
    _register_bridge()
    client = TestClient(app)
    snap = {
        "timeline_name": "LongVideo_20m",
        "timeline_fps": 24.0,
        "timeline_start_frame": 86400,
        "has_mark_in_out": True,
        "mark_in_sec": 10.0,
        "mark_out_sec": 30.0,
        "items": [
            {"tl_start": 0.0, "tl_end": 8.0, "file_path": "/a.mp4"},
            {"tl_start": 12.0, "tl_end": 20.0, "file_path": "/b.mp4"},
            {"tl_start": 20.0, "tl_end": 28.0, "file_path": "/b.mp4"},
            {"tl_start": 40.0, "tl_end": 55.0, "file_path": "/c.mp4"},
        ],
    }
    with patch.object(bridge_manager, "execute_command", new=AsyncMock(return_value=snap)):
        r = client.post("/api/sfx/resolve-context?track_index=2&use_mark_in_out=true")
    assert r.status_code == 200
    data = r.json()
    assert data["clip_count"] == 2
    assert data["cut_boundaries_sec"] == [20.0]
    assert data["has_mark_in_out"] is True


def test_bgm_direct_filters_scenes_to_mark_in_out():
    bridge_manager.reset_for_tests()
    client = TestClient(app)
    cue_sheet_json = """
    {
      "timeline_duration_sec": 120.0,
      "scenes": [
        {"id": "s1", "label": "Intro", "start_sec": 0.0, "end_sec": 20.0, "mood": "chill", "energy": 0.3, "prompt": "calm ambient pad"},
        {"id": "s2", "label": "Core", "start_sec": 20.0, "end_sec": 70.0, "mood": "tech", "energy": 0.6, "prompt": "minimal tech pulse"},
        {"id": "s3", "label": "Outro", "start_sec": 70.0, "end_sec": 120.0, "mood": "uplifting", "energy": 0.8, "prompt": "warm synth outro"}
      ],
      "silence_drops": [
        {"start_sec": 5.0, "end_sec": 7.0, "reason": "hook"},
        {"start_sec": 45.0, "end_sec": 47.0, "reason": "twist"}
      ]
    }
    """
    resp = client.post(
        "/api/bgm/direct",
        json={
            "cue_sheet_json": cue_sheet_json,
            "timeline_duration_sec": 120.0,
            "clamp_to_timeline": False,
            "use_mark_in_out": True,
            "mark_in_sec": 30.0,
            "mark_out_sec": 60.0,
        },
    )
    assert resp.status_code == 200
    sheet = resp.json()["cue_sheet"]
    assert len(sheet["scenes"]) == 1
    assert sheet["scenes"][0]["label"] == "Core"
    assert sheet["scenes"][0]["start_sec"] == 30.0
    assert sheet["scenes"][0]["end_sec"] == 60.0
    assert len(sheet["silence_drops"]) == 1
    assert sheet["silence_drops"][0]["reason"] == "twist"


def test_broll_match_and_apply_filter_by_mark_in_out(tmp_path: Path):
    _register_bridge()
    client = TestClient(app)
    v1 = tmp_path / "01_early.mp4"
    v2 = tmp_path / "02_mid.mp4"
    v1.write_bytes(b"fake")
    v2.write_bytes(b"fake")

    match_resp = client.post(
        "/api/broll/match",
        json={
            "clips": [
                {"id": 1, "title": "01_early", "filename": "01_early.mp4", "start_sec": 5.0, "end_sec": 9.0},
                {"id": 2, "title": "02_mid", "filename": "02_mid.mp4", "start_sec": 45.0, "end_sec": 50.0},
            ],
            "videos": [
                {"filename": "01_early.mp4", "stem": "01_early", "file_path": str(v1), "duration_sec": 5.0},
                {"filename": "02_mid.mp4", "stem": "02_mid", "file_path": str(v2), "duration_sec": 5.0},
            ],
            "use_mark_in_out": True,
            "mark_in_sec": 30.0,
            "mark_out_sec": 60.0,
        },
    )
    assert match_resp.status_code == 200
    assert match_resp.json()["total_clips"] == 1
    assert match_resp.json()["items"][0]["clip"]["id"] == 2

    with patch.object(
        bridge_manager, "execute_command", new=AsyncMock(return_value={"placed": 1})
    ) as mock_exec:
        apply_resp = client.post(
            "/api/broll/apply",
            json={
                "clips": [
                    {"id": 1, "title": "01_early", "file_path": str(v1), "start_sec": 5.0},
                    {"id": 2, "title": "02_mid", "file_path": str(v2), "start_sec": 45.0},
                ],
                "video_track_index": 3,
                "replace_existing": True,
                "use_mark_in_out": True,
                "mark_in_sec": 30.0,
                "mark_out_sec": 60.0,
            },
        )
    assert apply_resp.status_code == 200
    assert apply_resp.json()["requested_clips"] == 1
    sent_payload = mock_exec.await_args.args[1]
    assert sent_payload["useMarkInOut"] is True
    assert sent_payload["markInSec"] == 30.0
    assert sent_payload["markOutSec"] == 60.0
    assert len(sent_payload["clips"]) == 1
    assert sent_payload["clips"][0]["id"] == 2


def test_auto_images_match_and_apply_filter_by_mark_in_out(tmp_path: Path):
    _register_bridge()
    client = TestClient(app)
    i1 = tmp_path / "01_early.png"
    i2 = tmp_path / "02_mid.png"
    i1.write_bytes(b"png")
    i2.write_bytes(b"png")

    match_resp = client.post(
        "/api/auto-images/match",
        json={
            "clips": [
                {"id": 1, "title": "01_early", "filename": "01_early.png", "start_sec": 4.0, "duration_sec": 2.0},
                {"id": 2, "title": "02_mid", "filename": "02_mid.png", "start_sec": 52.0, "duration_sec": 3.0},
            ],
            "images": [
                {"filename": "01_early.png", "stem": "01_early", "file_path": str(i1)},
                {"filename": "02_mid.png", "stem": "02_mid", "file_path": str(i2)},
            ],
            "use_mark_in_out": True,
            "mark_in_sec": 40.0,
            "mark_out_sec": 80.0,
        },
    )
    assert match_resp.status_code == 200
    assert match_resp.json()["total_clips"] == 1
    assert match_resp.json()["items"][0]["clip"]["id"] == 2

    with patch.object(
        bridge_manager, "execute_command", new=AsyncMock(return_value={"placed": 1})
    ) as mock_exec:
        apply_resp = client.post(
            "/api/auto-images/apply",
            json={
                "clips": [
                    {"id": 1, "title": "01_early", "file_path": str(i1), "start_sec": 4.0, "duration_sec": 2.0},
                    {"id": 2, "title": "02_mid", "file_path": str(i2), "start_sec": 52.0, "duration_sec": 3.0},
                ],
                "green_screen_mode": "off",
                "use_mark_in_out": True,
                "mark_in_sec": 40.0,
                "mark_out_sec": 80.0,
            },
        )
    assert apply_resp.status_code == 200
    assert apply_resp.json()["requested_clips"] == 1
    sent_payload = mock_exec.await_args.args[1]
    assert sent_payload["useMarkInOut"] is True
    assert len(sent_payload["clips"]) == 1
    assert sent_payload["clips"][0]["id"] == 2


def test_image_anim_context_and_remove_batch_filter_by_mark_in_out():
    _register_bridge()
    client = TestClient(app)
    snap = {
        "project_name": "LongFormProject",
        "timeline_name": "LongVideo_20m",
        "timeline_fps": 24.0,
        "timeline_start_frame": 86400,
        "timeline_width": 1920,
        "timeline_height": 1080,
        "video_track_count": 3,
        "audio_track_count": 4,
        "playhead_sec": 15.0,
        "playhead_frame": 86760,
        "has_mark_in_out": True,
        "mark_in_sec": 10.0,
        "mark_out_sec": 25.0,
        "clips": [
            {"track_index": 2, "clip_index": 0, "name": "ImgA", "tl_start": 2.0, "tl_end": 5.0},
            {"track_index": 2, "clip_index": 1, "name": "ImgB", "tl_start": 12.0, "tl_end": 18.0},
            {"track_index": 2, "clip_index": 2, "name": "ImgC", "tl_start": 35.0, "tl_end": 40.0},
        ],
    }

    async def fake_exec(action, payload=None, **kwargs):
        if action == "get_image_anim_context":
            return snap
        if action == "remove_image_anim":
            return {"removed_nodes": 1, "removed_sfx_clips": 1}
        raise AssertionError(f"Unexpected action {action}")

    with patch.object(bridge_manager, "execute_command", new=AsyncMock(side_effect=fake_exec)) as mock_exec:
        r_ctx = client.get("/api/image-anim/context?use_mark_in_out=true")
        assert r_ctx.status_code == 200
        assert [c["name"] for c in r_ctx.json()["clips"]] == ["ImgB"]

        r_rem = client.post(
            "/api/image-anim/remove-batch",
            json={"track_index": 2, "use_mark_in_out": True},
        )
        assert r_rem.status_code == 200
        assert r_rem.json()["total_clips"] == 1
        assert r_rem.json()["removed_clips"] == 1


def test_markings_playhead_exposes_mark_in_out():
    _register_bridge()
    client = TestClient(app)
    with patch.object(
        bridge_manager,
        "execute_command",
        new=AsyncMock(
            return_value={
                "timeline_name": "LongVideo_20m",
                "timeline_fps": 24.0,
                "playhead_sec": 42.5,
                "timecode": "01:00:42:12",
                "video_track_count": 3,
                "audio_track_count": 4,
                "has_mark_in_out": True,
                "mark_in_sec": 40.0,
                "mark_out_sec": 65.0,
            }
        ),
    ):
        resp = client.get("/api/markings/playhead")
    assert resp.status_code == 200
    body = resp.json()
    assert body["has_mark_in_out"] is True
    assert body["mark_in_sec"] == 40.0
    assert body["mark_out_sec"] == 65.0


@pytest.mark.parametrize("style", ["motion_graphics", "kinetic", "eclipse"])
def test_motion_plan_filters_words_and_slots_to_mark_in_out(style: str):
    bridge_manager.reset_for_tests()
    client = TestClient(app)
    words = [
        {"word": "Early", "start": 1.0, "end": 1.5},
        {"word": "hook", "start": 1.6, "end": 2.0},
        {"word": "Now", "start": 30.0, "end": 30.4},
        {"word": "build", "start": 30.5, "end": 31.0},
        {"word": "faster", "start": 31.1, "end": 31.8},
        {"word": "apps", "start": 31.9, "end": 32.5},
        {"word": "today", "start": 32.6, "end": 33.4},
        {"word": "Late", "start": 80.0, "end": 80.5},
        {"word": "outro", "start": 80.6, "end": 81.2},
    ]
    resp = client.post(
        "/api/motion/plan",
        json={
            "source_mode": "words",
            "words": words,
            "style": style,
            "use_mark_in_out": True,
            "mark_in_sec": 29.0,
            "mark_out_sec": 35.0,
        },
    )
    assert resp.status_code == 200
    slots = resp.json()["slots"]
    assert len(slots) >= 1
    for slot in slots:
        assert slot["end_sec"] > 29.0
        assert slot["start_sec"] < 35.0
