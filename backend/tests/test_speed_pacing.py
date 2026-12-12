"""Unit & API tests for Speed & Pacing (native OTIO LinearTimeWarp)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.speed_engine import compute_speed_preview, patch_otio_timeline
from app.core.speed_schemas import SpeedClipInfo
from app.main import app


def _make_clip(
    name: str,
    start_val: float,
    dur_val: float,
    rate: float,
    existing_speed: float | None = None,
) -> dict[str, Any]:
    effects: list[dict[str, Any]] = []
    if existing_speed is not None and abs(existing_speed - 1.0) > 1e-4:
        effects.append(
            {
                "OTIO_SCHEMA": "LinearTimeWarp.1",
                "effect_name": "LinearTimeWarp",
                "metadata": {},
                "name": f"Prev_{existing_speed:g}x",
                "time_scalar": float(existing_speed),
            }
        )
    return {
        "OTIO_SCHEMA": "Clip.2",
        "name": name,
        "metadata": {},
        "effects": effects,
        "markers": [],
        "source_range": {
            "OTIO_SCHEMA": "TimeRange.1",
            "start_time": {
                "OTIO_SCHEMA": "RationalTime.1",
                "rate": rate,
                "value": start_val,
            },
            "duration": {
                "OTIO_SCHEMA": "RationalTime.1",
                "rate": rate,
                "value": dur_val,
            },
        },
    }


def _make_gap(dur_val: float, rate: float) -> dict[str, Any]:
    return {
        "OTIO_SCHEMA": "Gap.1",
        "name": "",
        "metadata": {},
        "effects": [],
        "markers": [],
        "source_range": {
            "OTIO_SCHEMA": "TimeRange.1",
            "start_time": {
                "OTIO_SCHEMA": "RationalTime.1",
                "rate": rate,
                "value": 0.0,
            },
            "duration": {
                "OTIO_SCHEMA": "RationalTime.1",
                "rate": rate,
                "value": dur_val,
            },
        },
    }


def _sample_otio(fps: float = 24.0) -> dict[str, Any]:
    """Build a realistic 2-clip (10s + 20s = 30s) Resolve OTIO timeline with 24fps V1 and 48kHz A1."""
    return {
        "OTIO_SCHEMA": "Timeline.1",
        "name": "LongForm_Raw",
        "global_start_time": {
            "OTIO_SCHEMA": "RationalTime.1",
            "rate": fps,
            "value": 86400.0,
        },
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "name": "tracks",
            "children": [
                {
                    "OTIO_SCHEMA": "Track.1",
                    "name": "Video 1",
                    "kind": "Video",
                    "children": [
                        _make_clip("Take_01.mov", 0.0, 10.0 * fps, fps),
                        _make_clip("Take_02.mov", 0.0, 20.0 * fps, fps),
                    ],
                },
                {
                    "OTIO_SCHEMA": "Track.1",
                    "name": "Audio 1",
                    "kind": "Audio",
                    "children": [
                        _make_clip("Take_01.mov", 0.0, 10.0 * 48000.0, 48000.0),
                        _make_clip("Take_02.mov", 0.0, 20.0 * 48000.0, 48000.0),
                    ],
                },
            ],
        },
    }


def _clip_seconds(clip: dict[str, Any]) -> float:
    dur = clip["source_range"]["duration"]
    return float(dur["value"]) / float(dur["rate"])


def _clip_scalar(clip: dict[str, Any]) -> float:
    for eff in clip.get("effects") or []:
        if str(eff.get("OTIO_SCHEMA") or "").startswith("LinearTimeWarp"):
            return float(eff["time_scalar"])
    return 1.0


def test_entire_timeline_125x_keeps_v1_and_a1_frame_locked() -> None:
    otio = _sample_otio(fps=24.0)
    patched, stats = patch_otio_timeline(
        otio,
        speed_factor=1.25,
        scope="entire_timeline",
        new_timeline_name="LongForm_1.25x_Fast",
    )

    assert patched["name"] == "LongForm_1.25x_Fast"
    assert stats["original_duration_sec"] == 30.0
    assert stats["new_duration_sec"] == 24.0
    assert stats["time_saved_sec"] == 6.0
    assert stats["retimed_video_clips"] == 2
    assert stats["retimed_audio_clips"] == 2

    v_clips = patched["tracks"]["children"][0]["children"]
    a_clips = patched["tracks"]["children"][1]["children"]
    assert len(v_clips) == 2 and len(a_clips) == 2

    for vc, ac in zip(v_clips, a_clips):
        assert _clip_scalar(vc) == pytest.approx(1.25)
        assert _clip_scalar(ac) == pytest.approx(1.25)
        # V1 (24fps) and A1 (48kHz) must have identical timeline durations
        assert _clip_seconds(vc) == pytest.approx(_clip_seconds(ac), abs=1e-6)

    assert _clip_seconds(v_clips[0]) == pytest.approx(8.0)
    assert _clip_seconds(v_clips[1]) == pytest.approx(16.0)


def test_entire_timeline_150x_and_reset_to_1x() -> None:
    otio = _sample_otio(fps=30.0)
    fast_otio, fast_stats = patch_otio_timeline(
        otio,
        speed_factor=1.5,
        scope="entire_timeline",
    )
    assert fast_stats["original_duration_sec"] == 30.0
    assert fast_stats["new_duration_sec"] == 20.0
    assert fast_stats["time_saved_sec"] == 10.0

    # Now re-apply 1.0x onto the already-1.5x timeline -> must restore original 30.0s & strip LinearTimeWarp
    reset_otio, reset_stats = patch_otio_timeline(
        fast_otio,
        speed_factor=1.0,
        scope="entire_timeline",
    )
    assert reset_stats["original_duration_sec"] == 20.0
    assert reset_stats["new_duration_sec"] == 30.0

    for tr in reset_otio["tracks"]["children"]:
        for c in tr["children"]:
            assert _clip_scalar(c) == 1.0
            assert c["effects"] == []

    # Switching directly from 1.5x -> 1.25x should yield 24.0s (not 16.0s!)
    switched, sw_stats = patch_otio_timeline(
        fast_otio,
        speed_factor=1.25,
        scope="entire_timeline",
    )
    assert sw_stats["new_duration_sec"] == 24.0
    v_clips = switched["tracks"]["children"][0]["children"]
    assert all(_clip_scalar(c) == pytest.approx(1.25) for c in v_clips)


def test_marked_range_splits_boundary_clip_into_three_synced_subclips() -> None:
    """Single 30s clip on V1 + A1 with Mark In=5s, Mark Out=20s at 1.5x ->
    [0..5s @ 1.0x] + [5..15s (15s source @ 1.5x = 10s)] + [15..25s (10s @ 1.0x)] = 25s total.
    """
    fps = 24.0
    otio = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": "SingleTake",
        "global_start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": 0.0},
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "children": [
                {
                    "OTIO_SCHEMA": "Track.1",
                    "kind": "Video",
                    "children": [_make_clip("Main.mov", 100.0, 30.0 * fps, fps)],
                },
                {
                    "OTIO_SCHEMA": "Track.1",
                    "kind": "Audio",
                    "children": [_make_clip("Main.mov", 200000.0, 30.0 * 48000.0, 48000.0)],
                },
            ],
        },
    }

    patched, stats = patch_otio_timeline(
        otio,
        speed_factor=1.5,
        scope="marked_range",
        mark_in_sec=5.0,
        mark_out_sec=20.0,
    )

    assert stats["original_duration_sec"] == 30.0
    assert stats["new_duration_sec"] == 25.0
    assert stats["time_saved_sec"] == 5.0
    assert stats["split_clips"] == 1
    assert stats["retimed_video_clips"] == 1
    assert stats["retimed_audio_clips"] == 1

    v_parts = patched["tracks"]["children"][0]["children"]
    a_parts = patched["tracks"]["children"][1]["children"]
    assert len(v_parts) == 3 and len(a_parts) == 3

    # Part 0: intro 5s @ 1.0x
    assert _clip_scalar(v_parts[0]) == 1.0
    assert _clip_seconds(v_parts[0]) == pytest.approx(5.0)
    assert v_parts[0]["source_range"]["start_time"]["value"] == pytest.approx(100.0)
    assert _clip_seconds(a_parts[0]) == pytest.approx(5.0)
    assert a_parts[0]["source_range"]["start_time"]["value"] == pytest.approx(200000.0)

    # Part 1: middle 15s source @ 1.5x -> 10s timeline duration
    assert _clip_scalar(v_parts[1]) == pytest.approx(1.5)
    assert _clip_seconds(v_parts[1]) == pytest.approx(10.0)
    assert v_parts[1]["source_range"]["start_time"]["value"] == pytest.approx(100.0 + 5.0 * fps)
    assert _clip_scalar(a_parts[1]) == pytest.approx(1.5)
    assert _clip_seconds(a_parts[1]) == pytest.approx(10.0)
    assert a_parts[1]["source_range"]["start_time"]["value"] == pytest.approx(200000.0 + 5.0 * 48000.0)

    # Part 2: outro 10s @ 1.0x starting at source offset +20s
    assert _clip_scalar(v_parts[2]) == 1.0
    assert _clip_seconds(v_parts[2]) == pytest.approx(10.0)
    assert v_parts[2]["source_range"]["start_time"]["value"] == pytest.approx(100.0 + 20.0 * fps)
    assert _clip_scalar(a_parts[2]) == 1.0
    assert _clip_seconds(a_parts[2]) == pytest.approx(10.0)
    assert a_parts[2]["source_range"]["start_time"]["value"] == pytest.approx(200000.0 + 20.0 * 48000.0)


def test_gap_scaling_preserves_sync() -> None:
    fps = 24.0
    otio = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": "WithGap",
        "global_start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": 0.0},
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "children": [
                {
                    "OTIO_SCHEMA": "Track.1",
                    "kind": "Video",
                    "children": [
                        _make_clip("A.mov", 0.0, 10.0 * fps, fps),
                        _make_gap(5.0 * fps, fps),
                        _make_clip("B.mov", 0.0, 10.0 * fps, fps),
                    ],
                },
                {
                    "OTIO_SCHEMA": "Track.1",
                    "kind": "Audio",
                    "children": [
                        _make_clip("A.mov", 0.0, 10.0 * 48000.0, 48000.0),
                        _make_gap(5.0 * 48000.0, 48000.0),
                        _make_clip("B.mov", 0.0, 10.0 * 48000.0, 48000.0),
                    ],
                },
            ],
        },
    }
    patched, stats = patch_otio_timeline(otio, speed_factor=1.25, scope="entire_timeline")
    assert stats["original_duration_sec"] == 25.0
    assert stats["new_duration_sec"] == 20.0
    v_gap = patched["tracks"]["children"][0]["children"][1]
    a_gap = patched["tracks"]["children"][1]["children"][1]
    assert _clip_seconds(v_gap) == pytest.approx(4.0)
    assert _clip_seconds(a_gap) == pytest.approx(4.0)


def test_compute_speed_preview() -> None:
    clips = [
        SpeedClipInfo(clip_index=0, name="Intro", tl_start=0.0, tl_end=10.0, duration_sec=10.0),
        SpeedClipInfo(clip_index=1, name="Body", tl_start=10.0, tl_end=70.0, duration_sec=60.0),
    ]
    res_full = compute_speed_preview(clips, speed_factor=1.25, scope="entire_timeline")
    assert res_full.original_duration_sec == 70.0
    assert res_full.new_duration_sec == 56.0
    assert res_full.time_saved_sec == 14.0
    assert res_full.affected_clips == 2

    res_range = compute_speed_preview(
        clips,
        speed_factor=1.5,
        scope="marked_range",
        mark_in_sec=10.0,
        mark_out_sec=70.0,
    )
    assert res_range.original_duration_sec == 70.0
    assert res_range.new_duration_sec == 50.0
    assert res_range.time_saved_sec == 20.0
    assert res_range.affected_clips == 1
    assert res_range.unchanged_clips == 1


def test_speed_api_context_preview_and_apply(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from app.api import speed_routes

    monkeypatch.setattr(speed_routes, "get_project_media_dir", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(speed_routes.bridge_manager, "is_connected", lambda: True)

    async def fake_execute(action: str, payload: dict[str, Any] | None = None, timeout_sec: float = 60.0) -> dict[str, Any]:
        payload = payload or {}
        if action == "get_speed_context":
            return {
                "project_name": "YouTube_Long",
                "timeline_name": "Main_Edit",
                "timeline_fps": 24.0,
                "video_track_index": 1,
                "audio_track_index": 1,
                "video_track_count": 2,
                "audio_track_count": 2,
                "has_mark_in_out": True,
                "mark_in_sec": 5.0,
                "mark_out_sec": 25.0,
                "audio_clip_count": 2,
                "video_items": [
                    {"clip_index": 0, "name": "Take_01.mov", "tl_start": 0.0, "tl_end": 10.0, "in_marked_range": True},
                    {"clip_index": 1, "name": "Take_02.mov", "tl_start": 10.0, "tl_end": 30.0, "in_marked_range": True},
                ],
            }
        if action == "export_timeline_otio":
            export_path = Path(payload["exportPath"])
            export_path.write_text(json.dumps(_sample_otio(fps=24.0)), encoding="utf-8")
            return {"exported": True, "path": str(export_path)}
        if action == "import_timeline_otio":
            otio_path = Path(payload["otioPath"])
            assert otio_path.is_file()
            return {"timeline_name": payload["timelineName"], "video_clips": 2, "audio_clips": 2}
        raise AssertionError(f"Unexpected bridge action: {action}")

    monkeypatch.setattr(speed_routes.bridge_manager, "execute_command", fake_execute)

    client = TestClient(app)

    ctx_resp = client.get("/api/speed/context")
    assert ctx_resp.status_code == 200
    ctx_data = ctx_resp.json()
    assert ctx_data["connected"] is True
    assert ctx_data["timeline_name"] == "Main_Edit"
    assert ctx_data["has_mark_in_out"] is True
    assert len(ctx_data["video_clips"]) == 2

    prev_resp = client.post(
        "/api/speed/preview",
        json={
            "speed_factor": 1.25,
            "scope": "entire_timeline",
            "clips": ctx_data["video_clips"],
        },
    )
    assert prev_resp.status_code == 200
    assert prev_resp.json()["time_saved_sec"] == 6.0

    apply_resp = client.post(
        "/api/speed/apply",
        json={
            "speed_factor": 1.25,
            "scope": "entire_timeline",
            "video_track_index": 1,
            "audio_track_index": 1,
        },
    )
    assert apply_resp.status_code == 200
    apply_data = apply_resp.json()
    assert apply_data["new_timeline_name"] == "Main_Edit_1.25x_Fast"
    assert apply_data["time_saved_sec"] == 6.0
    assert apply_data["retimed_video_clips"] == 2
    assert apply_data["retimed_audio_clips"] == 2

    # Invalid speed factor must be rejected by Pydantic validation
    bad_resp = client.post(
        "/api/speed/apply",
        json={"speed_factor": 2.75, "scope": "entire_timeline"},
    )
    assert bad_resp.status_code == 422
