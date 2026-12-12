"""Unit & route tests for Image Animation + Auto-Synced SFX."""

from __future__ import annotations

import math
import wave
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api.image_anim_routes import _LAST_APPLIED_PARAMS, _UNDO_STACK
from app.config import REPO_ROOT
from app.core.image_anim_engine import (
    IMAGE_ANIM_PRESETS,
    build_animation_keyframes,
    compute_image_anim_sfx_gain_db,
    compute_sfx_placement,
    select_matching_sfx,
)
from app.core.image_anim_schemas import ImageAnimParams
from app.core.sfx_library import load_sfx_catalog, render_leveled_sfx_clip
from app.core.sfx_schemas import SfxAsset
from app.main import app


def _make_asset(
    asset_id: str,
    name: str,
    category: str,
    sync_mode: str = "start",
    duration_ms: int = 350,
    peak_offset_ms: int = 0,
) -> SfxAsset:
    return SfxAsset(
        id=asset_id,
        name=name,
        category=category,  # type: ignore[arg-type]
        source_path=f"/tmp/{name}.wav",
        cached_wav_path=f"/tmp/{name}_cached.wav",
        sync_mode=sync_mode,  # type: ignore[arg-type]
        duration_ms=duration_ms,
        trimmed_start_ms=40,
        trimmed_end_ms=40 + duration_ms,
        peak_offset_ms=peak_offset_ms,
        integrated_lufs=-18.0,
        peak_dbfs=-2.0,
        tags=[category, name],
    )


def test_all_nine_presets_settle_at_resting_transform():
    assert len(IMAGE_ANIM_PRESETS) == 9
    for preset in IMAGE_ANIM_PRESETS:
        params = ImageAnimParams(
            preset_id=preset.id,
            duration_sec=preset.default_duration_sec,
            direction=preset.default_direction,
            motion_blur=preset.default_motion_blur,
            exit_animation="none",
        )
        out = build_animation_keyframes(
            params=params,
            fps=30.0,
            clip_duration_frames=90,
            zoom_x=0.5,
            zoom_y=0.5,
        )
        kfs = out["keyframes"]
        # Every animated channel must settle cleanly at the user's resting state
        if kfs["size"]:
            assert kfs["size"][-1][1] == pytest.approx(1.0, abs=1e-4)
        if kfs["x_size"]:
            assert kfs["x_size"][-1][1] == pytest.approx(1.0, abs=1e-4)
        if kfs["y_size"]:
            assert kfs["y_size"][-1][1] == pytest.approx(1.0, abs=1e-4)
        if kfs["center_x"]:
            assert kfs["center_x"][-1][1] == pytest.approx(0.5, abs=1e-4)
        if kfs["center_y"]:
            assert kfs["center_y"][-1][1] == pytest.approx(0.5, abs=1e-4)
        if kfs["angle"]:
            assert kfs["angle"][-1][1] == pytest.approx(0.0, abs=1e-4)
        if kfs["opacity"]:
            assert kfs["opacity"][-1][1] == pytest.approx(1.0, abs=1e-4)


def test_ball_drop_uses_independent_squash_stretch_and_floor_impact_offset():
    params = ImageAnimParams(preset_id="ball_drop", duration_sec=0.55)
    out = build_animation_keyframes(params=params, fps=30.0, clip_duration_frames=90)
    assert out["use_size_and_aspect"] is False
    assert len(out["keyframes"]["x_size"]) >= 5
    assert len(out["keyframes"]["y_size"]) >= 5
    assert len(out["keyframes"]["size"]) == 0
    # Impact offset must land on the first floor-hit frame (~34% of 550ms -> ~167-200ms), not 0ms
    assert 120 <= out["impact_offset_ms"] <= 240


def test_small_edit_zoom_scales_travel_distance_inversely():
    params = ImageAnimParams(preset_id="slide_up_pop", direction="bottom", duration_sec=0.30)
    normal = build_animation_keyframes(params=params, fps=30.0, clip_duration_frames=90, zoom_x=1.0, zoom_y=1.0)
    small_icon = build_animation_keyframes(params=params, fps=30.0, clip_duration_frames=90, zoom_x=0.35, zoom_y=0.35)
    # Starting Y is further below 0.5 for a smaller icon so screen travel stays crisp
    assert small_icon["keyframes"]["center_y"][0][1] < normal["keyframes"]["center_y"][0][1]


def test_exit_animation_appended_and_clamped_on_short_clips():
    params = ImageAnimParams(
        preset_id="pop_up",
        duration_sec=0.25,
        exit_animation="pop_out",
        exit_duration_sec=0.25,
    )
    out = build_animation_keyframes(params=params, fps=24.0, clip_duration_frames=48)
    assert out["exit_start_frame"] is not None
    assert out["keyframes"]["size"][-1][1] == pytest.approx(0.0, abs=1e-4)

    # Very short clip (8 frames) should skip exit rather than colliding with intro
    short_out = build_animation_keyframes(params=params, fps=24.0, clip_duration_frames=8)
    assert short_out["exit_start_frame"] is None


def test_sfx_matching_and_zero_trailing_sync():
    catalog = [
        _make_asset("a1", "pop_up_256kbps_cbr", "pop", "start", duration_ms=260),
        _make_asset("a2", "transition_short_transition_2", "whoosh", "peak", duration_ms=420, peak_offset_ms=180),
        _make_asset("a3", "impact_heavy_object_hit_and_body_thud", "hit", "start", duration_ms=1800),
        _make_asset("a4", "money_cash_ting", "ui", "start", duration_ms=400),
    ]
    assert select_matching_sfx("pop_up", catalog).id == "a1"  # type: ignore[union-attr]
    assert select_matching_sfx("slide_up_pop", catalog).id == "a2"  # type: ignore[union-attr]
    assert select_matching_sfx("ball_drop", catalog).id == "a3"  # type: ignore[union-attr]
    assert select_matching_sfx("cash_ping", catalog).id == "a4"  # type: ignore[union-attr]

    # Whoosh peak alignment shifts start earlier by peak_offset_ms (180ms)
    whoosh_plan = compute_sfx_placement(
        clip_tl_start_sec=10.0,
        clip_duration_sec=2.0,
        impact_offset_ms=120,
        animation_duration_sec=0.28,
        asset=catalog[1],
    )
    assert whoosh_plan.sfx_start_sec == pytest.approx(10.0 + 0.12 - 0.18, abs=1e-3)

    # Long thud (1800ms) gets clamped so it doesn't trail past the 0.55s Ball Drop animation
    thud_plan = compute_sfx_placement(
        clip_tl_start_sec=5.0,
        clip_duration_sec=3.0,
        impact_offset_ms=180,
        animation_duration_sec=0.55,
        asset=catalog[2],
    )
    assert thud_plan.sfx_start_sec == pytest.approx(5.18, abs=1e-3)
    assert thud_plan.render_duration_ms <= 600


def test_apply_undo_remove_routes_with_mocked_bridge():
    _UNDO_STACK.clear()
    _LAST_APPLIED_PARAMS.clear()

    mock_ctx = {
        "project_name": "Demo",
        "timeline_name": "Main",
        "timeline_fps": 30.0,
        "timeline_start_frame": 0,
        "timeline_width": 1920,
        "timeline_height": 1080,
        "video_track_count": 3,
        "audio_track_count": 4,
        "playhead_sec": 4.2,
        "playhead_frame": 126,
        "clips": [
            {
                "track_index": 2,
                "clip_index": 0,
                "name": "claude_icon.png",
                "file_path": "/tmp/claude_icon.png",
                "tl_start": 4.0,
                "tl_end": 7.0,
                "tl_start_frame": 120,
                "tl_end_frame": 210,
                "duration_frames": 90,
                "is_under_playhead": True,
                "has_fusion_comp": True,
                "has_delta_keyer": True,
                "has_image_anim": False,
                "edit_transform": {"zoom_x": 0.4, "zoom_y": 0.4, "pan": 200.0, "tilt": -100.0},
            }
        ],
    }

    async def fake_execute(action: str, payload: dict):
        if action == "get_image_anim_context":
            return mock_ctx
        if action == "apply_image_anim":
            mock_ctx["clips"][0]["has_image_anim"] = True
            mock_ctx["clips"][0]["applied_preset_id"] = payload["presetId"]
            return {"applied": True, "sfx_placed": False}
        if action == "remove_image_anim":
            mock_ctx["clips"][0]["has_image_anim"] = False
            mock_ctx["clips"][0]["applied_preset_id"] = None
            return {"removed_nodes": 1, "removed_sfx_clips": 1, "restored_crop": False}
        raise AssertionError(f"Unexpected action: {action}")

    client = TestClient(app)
    with (
        patch("app.api.image_anim_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.image_anim_routes.bridge_manager.execute_command", new=AsyncMock(side_effect=fake_execute)),
    ):
        # 1. Context detects active playhead clip
        res_ctx = client.get("/api/image-anim/context")
        assert res_ctx.status_code == 200
        assert res_ctx.json()["active_clip"]["name"] == "claude_icon.png"
        assert res_ctx.json()["active_clip"]["has_delta_keyer"] is True

        # 2. Apply first preset (pop_up, sfx disabled so no ffmpeg needed in unit test)
        res_apply1 = client.post(
            "/api/image-anim/apply",
            json={"track_index": 2, "clip_index": 0, "params": {"preset_id": "pop_up", "sfx_enabled": False}},
        )
        assert res_apply1.status_code == 200
        assert res_apply1.json()["undo_available"] is True

        # 3. Apply second preset (ball_drop) -> undo should restore pop_up
        res_apply2 = client.post(
            "/api/image-anim/apply",
            json={"track_index": 2, "clip_index": 0, "params": {"preset_id": "ball_drop", "sfx_enabled": False}},
        )
        assert res_apply2.status_code == 200

        res_undo1 = client.post("/api/image-anim/undo", json={"track_index": 2, "clip_index": 0})
        assert res_undo1.status_code == 200
        assert res_undo1.json()["restored_mode"] == "previous_animation"
        assert res_undo1.json()["restored_preset_id"] == "pop_up"

        # 4. Undo again -> restores original un-animated state
        res_undo2 = client.post("/api/image-anim/undo", json={"track_index": 2, "clip_index": 0})
        assert res_undo2.status_code == 200
        assert res_undo2.json()["restored_mode"] == "original"
        assert res_undo2.json()["undo_remaining"] == 0

        # 5. Remove button works cleanly
        res_rm = client.post("/api/image-anim/remove", json={"track_index": 2, "clip_index": 0})
        assert res_rm.status_code == 200
        assert res_rm.json()["removed_nodes"] == 1
        assert res_rm.json()["removed_sfx_clips"] == 1


def test_image_anim_sfx_gain_is_audible_and_never_clips():
    # Standard pop (-17.3 LUFS, -7.0 dBFS peak) should NOT be crushed by -15 dB
    pop_gain = compute_image_anim_sfx_gain_db("pop", asset_lufs=-17.3, asset_peak_dbfs=-7.0)
    assert -2.5 <= pop_gain <= 1.0

    # Quiet whoosh gets boosted cleanly without exceeding -1.0 dBFS peak ceiling
    whoosh_gain = compute_image_anim_sfx_gain_db("whoosh", asset_lufs=-24.0, asset_peak_dbfs=-8.0)
    assert whoosh_gain == pytest.approx(5.0, abs=0.05)

    # Loud peak asset is strictly clamped so peak + gain <= -1.0 dBFS
    hot_gain = compute_image_anim_sfx_gain_db("ui", asset_lufs=-24.0, asset_peak_dbfs=-2.0)
    assert hot_gain <= 1.0

    # User gain offset slider shifts gain predictably
    boosted = compute_image_anim_sfx_gain_db(
        "pop", asset_lufs=-17.3, asset_peak_dbfs=-7.0, gain_offset_db=3.0
    )
    assert boosted > pop_gain


def test_rendered_sfx_wavs_for_all_nine_presets_are_audible_and_trimmed(tmp_path: Path):
    """End-to-end audio audit: every preset renders an audible 48kHz stereo WAV with exact trimmed duration."""
    catalog = load_sfx_catalog(auto_index=False)
    if not catalog:
        pytest.skip("Local sfx_library cache not present in this environment")

    for preset in IMAGE_ANIM_PRESETS:
        params = ImageAnimParams(
            preset_id=preset.id,
            duration_sec=preset.default_duration_sec,
            direction=preset.default_direction,
            motion_blur=preset.default_motion_blur,
        )
        anim = build_animation_keyframes(params=params, fps=24.0, clip_duration_frames=72)
        chosen = select_matching_sfx(preset.id, catalog)
        assert chosen is not None, f"No SFX matched for {preset.id}"

        placement = compute_sfx_placement(
            clip_tl_start_sec=5.0,
            clip_duration_sec=3.0,
            impact_offset_ms=int(anim["impact_offset_ms"]),
            animation_duration_sec=float(anim["effective_intro_sec"]),
            asset=chosen,
        )
        gain_db = compute_image_anim_sfx_gain_db(
            category=chosen.category,
            asset_lufs=chosen.integrated_lufs,
            asset_peak_dbfs=chosen.peak_dbfs,
            gain_offset_db=0.0,
        )
        out_wav = tmp_path / f"test_{preset.id}.wav"
        render_leveled_sfx_clip(
            source_wav_path=chosen.cached_wav_path,
            out_wav_path=out_wav,
            category=chosen.category,
            gain_db=gain_db,
            duration_ms=placement.render_duration_ms,
        )
        assert out_wav.is_file()

        with wave.open(str(out_wav), "rb") as wf:
            assert wf.getnchannels() == 2
            assert wf.getframerate() == 48000
            assert wf.getsampwidth() == 2
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)

        actual_ms = (n_frames / 48000.0) * 1000.0
        # Verify -t truncation eliminated trailing digital silence (tolerance <= 30ms)
        assert abs(actual_ms - placement.render_duration_ms) <= 30.0, (
            f"{preset.id}: WAV duration {actual_ms:.1f}ms != target {placement.render_duration_ms}ms"
        )

        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        peak = float(np.max(np.abs(samples)))
        rms = float(np.sqrt(np.mean(samples * samples)))
        peak_dbfs = 20.0 * math.log10(max(peak, 1e-9))
        rms_dbfs = 20.0 * math.log10(max(rms, 1e-9))

        # Must be clearly audible (never -25 dBFS peak / -35 dBFS RMS) and never clipped
        assert -13.0 <= peak_dbfs <= -0.5, f"{preset.id}: peak {peak_dbfs:.1f} dBFS out of audible range"
        assert rms_dbfs >= -28.5, f"{preset.id}: RMS {rms_dbfs:.1f} dBFS too quiet"


def test_lua_bridge_enables_sfx_track_and_avoids_short_clip_truncation():
    lua_src = (REPO_ROOT / "resolve" / "scripts" / "SilenceCut.lua").read_text(encoding="utf-8")
    start = lua_src.index("local function handle_apply_image_anim")
    end = lua_src.index("local function handle_remove_image_anim", start)
    body = lua_src[start:end]

    assert 'tl:SetTrackEnable("audio", sfx_track, true)' in body
    assert "placed_item:SetClipEnabled(true)" in body
    assert "clip_info_full" in body
    assert "apply_image_anim_sfx" in body


def test_batch_track_rotation_cycles_presets_and_removes_cleanly():
    _UNDO_STACK.clear()
    _LAST_APPLIED_PARAMS.clear()

    # 5 clips on V5 (intentionally unsorted in raw snapshot) + 1 unrelated clip on V2
    mock_ctx = {
        "project_name": "Demo",
        "timeline_name": "Main",
        "timeline_fps": 30.0,
        "timeline_start_frame": 0,
        "timeline_width": 1920,
        "timeline_height": 1080,
        "video_track_count": 5,
        "audio_track_count": 4,
        "playhead_sec": 0.0,
        "playhead_frame": 0,
        "clips": [
            {
                "track_index": 2,
                "clip_index": 0,
                "name": "other_track_clip.png",
                "file_path": "/tmp/other.png",
                "tl_start": 0.0,
                "tl_end": 2.0,
                "tl_start_frame": 0,
                "tl_end_frame": 60,
                "duration_frames": 60,
            },
            *[
                {
                    "track_index": 5,
                    "clip_index": i,
                    "name": f"img_{i + 1}.png",
                    "file_path": f"/tmp/img_{i + 1}.png",
                    "tl_start": float(i * 3),
                    "tl_end": float(i * 3 + 2),
                    "tl_start_frame": i * 90,
                    "tl_end_frame": i * 90 + 60,
                    "duration_frames": 60,
                }
                for i in [3, 0, 4, 1, 2]
            ],
        ],
    }

    applied_calls: list[tuple[int, int, str]] = []
    removed_calls: list[tuple[int, int]] = []

    async def fake_execute(action: str, payload: dict):
        if action == "get_image_anim_context":
            return mock_ctx
        if action == "apply_image_anim":
            applied_calls.append((payload["trackIndex"], payload["clipIndex"], payload["presetId"]))
            return {"applied": True, "sfx_placed": False}
        if action == "remove_image_anim":
            removed_calls.append((payload["trackIndex"], payload["clipIndex"]))
            return {"removed_nodes": 1, "removed_sfx_clips": 1, "restored_crop": False}
        raise AssertionError(f"Unexpected action: {action}")

    client = TestClient(app)
    cycle = ["pop_up", "ball_drop", "slam_impact", "icon_tilt_pop"]
    with (
        patch("app.api.image_anim_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.image_anim_routes.bridge_manager.execute_command", new=AsyncMock(side_effect=fake_execute)),
    ):
        res_batch = client.post(
            "/api/image-anim/apply-batch",
            json={
                "track_index": 5,
                "preset_ids": cycle,
                "sfx_enabled": False,
                "audio_track_index": 3,
            },
        )
        assert res_batch.status_code == 200
        body = res_batch.json()
        assert body["track_index"] == 5
        assert body["total_clips"] == 5
        assert body["applied_count"] == 5
        # Verify chronological order and wrap-around: clip 5 cycles back to preset #1 ("pop_up")
        assert [r["clip_name"] for r in body["results"]] == [
            "img_1.png",
            "img_2.png",
            "img_3.png",
            "img_4.png",
            "img_5.png",
        ]
        assert [r["preset_id"] for r in body["results"]] == [
            "pop_up",
            "ball_drop",
            "slam_impact",
            "icon_tilt_pop",
            "pop_up",
        ]
        # Only track V5 clips were touched (never V2)
        assert all(track == 5 for track, _, _ in applied_calls)

        # Batch remove clears all 5 clips on V5
        res_rm = client.post("/api/image-anim/remove-batch", json={"track_index": 5})
        assert res_rm.status_code == 200
        rm_body = res_rm.json()
        assert rm_body["removed_clips"] == 5
        assert rm_body["removed_nodes"] == 5
        assert rm_body["removed_sfx_clips"] == 5
        assert len(removed_calls) == 5

        # Empty track returns 404
        res_empty = client.post(
            "/api/image-anim/apply-batch",
            json={"track_index": 4, "preset_ids": ["pop_up"], "sfx_enabled": False},
        )
        assert res_empty.status_code == 404
