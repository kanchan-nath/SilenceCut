"""Unit tests for the SilenceCut Screen Zoom & Pan Focus Animator (Feature 1)."""

from __future__ import annotations

import wave
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.screen_focus_engine import (
    SCREEN_FOCUS_SFX_PRESETS,
    build_screen_focus_keyframes,
    ensure_screen_focus_sfx_files,
)
from app.core.screen_focus_schemas import FocusWaypoint, ScreenFocusParams
from app.main import app

client = TestClient(app)

REPO_ROOT = Path(__file__).resolve().parents[2]
LUA_PATH = REPO_ROOT / "resolve" / "scripts" / "SilenceCut.lua"


def test_presets_endpoint_returns_focus_and_sfx_presets() -> None:
    res = client.get("/api/screen-focus/presets")
    assert res.status_code == 200
    body = res.json()
    assert len(body["focus_presets"]) >= 3
    sfx_ids = {s["id"] for s in body["sfx_presets"]}
    assert {"soft_whoosh", "crisp_ui_whoosh", "cinematic_glide", "subtle_click_glide", "none"}.issubset(
        sfx_ids
    )


def test_two_point_default_path_keyframes_and_y_inversion() -> None:
    """2-point path (Start -> End) produces Zoom In, Pan, and Zoom Out keyframes with Fusion Y inversion."""
    params = ScreenFocusParams(
        waypoints=[
            FocusWaypoint(x=0.25, y=0.30, zoom=2.2, hold_sec=0.35),
            FocusWaypoint(x=0.75, y=0.30, zoom=2.2, hold_sec=0.35),
        ],
        zoom_in_sec=0.5,
        pan_sec=1.2,
        zoom_out_sec=0.5,
        emphasis_mode="spotlight_dim",
        dim_opacity=0.62,
        focus_box_width=0.34,
        focus_box_height=0.18,
    )
    plan = build_screen_focus_keyframes(params, clip_duration_sec=4.0, fps=24.0)

    assert len(plan["size_keyframes"]) >= 4
    assert len(plan["center_keyframes"]) >= 4
    # First keyframe starts unzoomed at 1.0x centered at (0.5, 0.5)
    assert plan["size_keyframes"][0]["value"] == pytest.approx(1.0, abs=1e-4)
    assert plan["center_keyframes"][0]["x"] == pytest.approx(0.5, abs=1e-4)
    assert plan["center_keyframes"][0]["y"] == pytest.approx(0.5, abs=1e-4)
    # Peak zoom matches waypoint 1 (2.2x)
    assert plan["size_keyframes"][1]["value"] == pytest.approx(2.2, abs=1e-4)
    # UI y=0.30 -> Fusion y=0.70
    assert plan["focus_keyframes"][1]["x"] == pytest.approx(0.25, abs=1e-4)
    assert plan["focus_keyframes"][1]["y"] == pytest.approx(0.70, abs=1e-4)
    # Ends smoothly back at 1.0x
    assert plan["size_keyframes"][-1]["value"] == pytest.approx(1.0, abs=1e-4)
    # Emphasis opacity ramps in and out cleanly
    assert plan["emphasis_keyframes"][0]["value"] == pytest.approx(0.0, abs=1e-4)
    assert max(k["value"] for k in plan["emphasis_keyframes"]) == pytest.approx(0.62, abs=1e-4)
    assert plan["emphasis_keyframes"][-1]["value"] == pytest.approx(0.0, abs=1e-4)


def test_multi_waypoint_path_generates_intermediate_stops() -> None:
    """Adding extra waypoints (3+ points) produces ordered segments across all waypoints."""
    params = ScreenFocusParams(
        waypoints=[
            FocusWaypoint(x=0.20, y=0.25, zoom=2.0, hold_sec=0.2),
            FocusWaypoint(x=0.50, y=0.25, zoom=2.4, hold_sec=0.2),
            FocusWaypoint(x=0.80, y=0.60, zoom=2.1, hold_sec=0.2),
        ],
        zoom_in_sec=0.4,
        pan_sec=1.6,
        zoom_out_sec=0.4,
        emphasis_mode="highlight_box",
    )
    plan = build_screen_focus_keyframes(params, clip_duration_sec=5.0, fps=30.0)
    # Must visit all 3 waypoints' x coordinates in order
    xs = [round(k["x"], 2) for k in plan["focus_keyframes"]]
    assert 0.20 in xs
    assert 0.50 in xs
    assert 0.80 in xs
    assert xs.index(0.20) < xs.index(0.50) < xs.index(0.80)


def test_synthesized_sfx_files_are_valid_48khz_stereo_wav_and_synced(tmp_path) -> None:
    """Built-in smooth whoosh & UI SFX presets generate valid 48kHz stereo WAV files with synced cues."""
    sfx_dir = tmp_path / "sfx"
    for preset in SCREEN_FOCUS_SFX_PRESETS:
        if preset.id == "none":
            continue
        cues = ensure_screen_focus_sfx_files(
            sfx_dir,
            preset_id=preset.id,
            zoom_in_sec=0.5,
            pan_sec=1.2,
            zoom_out_sec=0.5,
            total_duration_sec=3.0,
            volume_db=-6.0,
            muted=False,
        )
        assert len(cues) == 3  # zoom_in, pan, zoom_out
        for cue in cues:
            wav_path = Path(cue["file_path"])
            assert wav_path.is_file()
            with wave.open(str(wav_path), "rb") as wf:
                assert wf.getnchannels() == 2
                assert wf.getframerate() == 48000
                assert wf.getnframes() > 4800  # > 100ms

    # Muted or preset='none' yields zero audio cues
    assert (
        ensure_screen_focus_sfx_files(
            sfx_dir,
            preset_id="soft_whoosh",
            zoom_in_sec=0.5,
            pan_sec=1.2,
            zoom_out_sec=0.5,
            total_duration_sec=3.0,
            volume_db=-6.0,
            muted=True,
        )
        == []
    )
    assert (
        ensure_screen_focus_sfx_files(
            sfx_dir,
            preset_id="none",
            zoom_in_sec=0.5,
            pan_sec=1.2,
            zoom_out_sec=0.5,
            total_duration_sec=3.0,
            volume_db=-6.0,
            muted=False,
        )
        == []
    )


def test_upload_image_and_serve_with_no_store_headers(tmp_path) -> None:
    """Uploading a macOS screenshot stores it cleanly and serves it with Cache-Control: no-store."""
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02"
        b"\x08\x02\x00\x00\x00\xfd\xd4\x9as\x00\x00\x00\x14IDATx\x9cc\xf8\xcf\xc0\xc0\x00\x00\x00\x00\xff\xff\x03\x00\x05\x00\x01"
        b"\x8d\xb5\x1e\xd4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    with patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path):
        res = client.post(
            "/api/screen-focus/upload-image",
            files={"file": ("gmail_screenshot.png", png_bytes, "image/png")},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["file_name"].endswith(".png")
        assert Path(body["file_path"]).is_file()
        assert "?v=" in body["preview_url"]

        stream_path = body["preview_url"].split("?")[0]
        img_res = client.get(stream_path)
        assert img_res.status_code == 200
        assert "no-store" in img_res.headers.get("cache-control", "").lower()


def test_apply_and_remove_screen_focus_routes_with_mocked_bridge(tmp_path) -> None:
    """Apply and Remove endpoints dispatch cleanly to Resolve bridge for both clip and attached image modes."""
    img_file = tmp_path / "gmail.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.status.return_value = {"timeline_fps": 24.0}
        mock_bm.execute_command = AsyncMock(
            return_value={
                "status": "ok",
                "timeline_name": "MainEdit",
                "track_index": 2,
                "audio_track_index": 3,
                "applied_clips": 1,
                "sfx_clips_added": 3,
                "project_saved": True,
            }
        )

        res = client.post(
            "/api/screen-focus/apply",
            json={
                "source_mode": "attached_image",
                "attached_image_path": str(img_file),
                "track_index": 2,
                "audio_track_index": 3,
                "use_mark_in_out": True,
                "duration_sec": 3.5,
                "params": {
                    "emphasis_mode": "highlight_box",
                    "sfx_preset": "soft_whoosh",
                    "sfx_volume_db": -6.0,
                    "sfx_muted": False,
                },
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["applied_clips"] == 1
        assert body["sfx_clips_added"] == 3
        assert mock_bm.execute_command.call_args.args[0] == "apply_screen_focus"
        sent = mock_bm.execute_command.call_args.args[1]
        assert sent["sourceMode"] == "attached_image"
        assert sent["attachedImagePath"] == str(img_file)
        assert sent["emphasisMode"] == "highlight_box"
        assert len(sent["sfxCues"]) == 3

        # Undo / Remove
        mock_bm.execute_command = AsyncMock(
            return_value={
                "status": "ok",
                "track_index": 2,
                "removed_clips": 1,
                "removed_sfx_clips": 3,
                "project_saved": True,
            }
        )
        rm_res = client.post(
            "/api/screen-focus/remove",
            json={"track_index": 2, "audio_track_index": 3, "use_mark_in_out": True},
        )
        assert rm_res.status_code == 200
        assert rm_res.json()["removed_clips"] == 1
        assert rm_res.json()["removed_sfx_clips"] == 3


def test_lua_screen_focus_handlers_quality_and_persistence() -> None:
    """SilenceCut.lua must expose Screen Focus handlers with Depth=4, Lanczos filtering, and _commit_fusion_comp."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    assert "local function handle_get_screen_focus_context" in lua_src
    assert "local function handle_apply_screen_focus" in lua_src
    assert "local function handle_remove_screen_focus" in lua_src
    assert 'action == "get_screen_focus_context"' in lua_src
    assert 'action == "apply_screen_focus"' in lua_src
    assert 'action == "remove_screen_focus"' in lua_src
    assert "apply_screen_focus = true" in lua_src
    assert "remove_screen_focus = true" in lua_src

    sf_start = lua_src.index("local function handle_apply_screen_focus")
    sf_end = lua_src.index("local function handle_remove_screen_focus", sf_start)
    sf_block = lua_src[sf_start:sf_end]
    assert "_set_lanczos_filter(dim_merge)" in sf_block
    assert "_set_lanczos_filter(b_merge)" in sf_block
    assert "_set_lanczos_filter(zoom_xf)" in sf_block
    assert 'SetInput("FilterMethod", "Lanczos")' not in sf_block
    assert 'SetInput("Depth", 4)' in sf_block
    assert "_commit_fusion_comp(" in sf_block
    assert "SilenceCut_SF_ZoomXF" in sf_block


def test_per_waypoint_shape_dimensions_and_aspect_correction() -> None:
    """Waypoints can independently pick rect, square, or circle with aspect-corrected width/height & corner radius."""
    params = ScreenFocusParams(
        waypoints=[
            FocusWaypoint(
                x=0.25,
                y=0.30,
                zoom=2.1,
                hold_sec=0.25,
                box_shape="rect",
                box_width=0.42,
                box_height=0.16,
                box_corner_radius=0.05,
            ),
            FocusWaypoint(
                x=0.55,
                y=0.40,
                zoom=2.3,
                hold_sec=0.25,
                box_shape="square",
                box_width=0.36,
                box_height=0.36,
            ),
            FocusWaypoint(
                x=0.80,
                y=0.60,
                zoom=2.0,
                hold_sec=0.25,
                box_shape="circle",
                box_width=0.30,
                box_height=0.30,
            ),
        ],
        zoom_in_sec=0.4,
        pan_sec=1.5,
        zoom_out_sec=0.4,
        emphasis_mode="spotlight_dim",
    )
    # 16:9 landscape timeline (1920x1080)
    plan = build_screen_focus_keyframes(
        params, clip_duration_sec=4.0, fps=24.0, timeline_width=1920, timeline_height=1080
    )

    widths = [k["value"] for k in plan["width_keyframes"]]
    heights = [k["value"] for k in plan["height_keyframes"]]
    radii = [k["value"] for k in plan["corner_radius_keyframes"]]

    # Waypoint 1 (rect): raw 0.42 x 0.16, corner radius 0.05
    assert widths[1] == pytest.approx(0.42, abs=1e-4)
    assert heights[1] == pytest.approx(0.16, abs=1e-4)
    assert radii[1] == pytest.approx(0.05, abs=1e-4)

    # Waypoint 2 (square on 16:9): eff_h = 0.36, eff_w = 0.36 / (1920/1080) = 0.2025
    aspect = 1920.0 / 1080.0
    assert any(abs(w - (0.36 / aspect)) < 1e-3 and abs(h - 0.36) < 1e-3 for w, h in zip(widths, heights))

    # Waypoint 3 (circle on 16:9): eff_h = 0.30, eff_w = 0.30 / aspect, corner_radius = 1.0
    assert any(
        abs(w - (0.30 / aspect)) < 1e-3 and abs(h - 0.30) < 1e-3 and abs(r - 1.0) < 1e-4
        for w, h, r in zip(widths, heights, radii)
    )

    # 9:16 vertical timeline (1080x1920)
    v_plan = build_screen_focus_keyframes(
        params, clip_duration_sec=4.0, fps=24.0, timeline_width=1080, timeline_height=1920
    )
    v_aspect = 1080.0 / 1920.0
    v_widths = [k["value"] for k in v_plan["width_keyframes"]]
    v_heights = [k["value"] for k in v_plan["height_keyframes"]]
    v_radii = [k["value"] for k in v_plan["corner_radius_keyframes"]]
    assert any(
        abs(w - 0.30) < 1e-3 and abs(h - (0.30 * v_aspect)) < 1e-3 and abs(r - 1.0) < 1e-4
        for w, h, r in zip(v_widths, v_heights, v_radii)
    )


def test_per_waypoint_mixed_emphasis_modes_and_lua_payload() -> None:
    """Mixing spotlight_dim, highlight_box, and zoom_only across waypoints emits separate spotlight/highlight tracks."""
    from app.core.screen_focus_engine import build_screen_focus_lua_payload

    params = ScreenFocusParams(
        waypoints=[
            FocusWaypoint(x=0.22, y=0.35, zoom=2.2, hold_sec=0.25, emphasis_mode="spotlight_dim"),
            FocusWaypoint(x=0.55, y=0.35, zoom=2.3, hold_sec=0.25, emphasis_mode="highlight_box"),
            FocusWaypoint(x=0.80, y=0.55, zoom=2.0, hold_sec=0.25, emphasis_mode="zoom_only"),
        ],
        zoom_in_sec=0.4,
        pan_sec=1.6,
        zoom_out_sec=0.4,
        emphasis_mode="spotlight_dim",
        dim_opacity=0.65,
        highlight_opacity=0.90,
    )
    payload = build_screen_focus_lua_payload(
        params, clip_duration_sec=4.0, fps=24.0, timeline_width=1920, timeline_height=1080
    )
    assert payload["hasSpotlight"] is True
    assert payload["hasHighlight"] is True

    kfs = payload["keyframes"]
    spot_vals = [k["value"] for k in kfs["spotlight_keyframes"]]
    hl_vals = [k["value"] for k in kfs["highlight_keyframes"]]

    # Starts and ends at 0
    assert spot_vals[0] == pytest.approx(0.0, abs=1e-4)
    assert spot_vals[-1] == pytest.approx(0.0, abs=1e-4)
    assert hl_vals[0] == pytest.approx(0.0, abs=1e-4)
    assert hl_vals[-1] == pytest.approx(0.0, abs=1e-4)

    # WP1: spotlight=0.65, highlight=0
    assert spot_vals[1] == pytest.approx(0.65, abs=1e-4)
    assert hl_vals[1] == pytest.approx(0.0, abs=1e-4)

    # WP2: spotlight=0, highlight=0.90
    assert any(abs(s) < 1e-4 and abs(h - 0.90) < 1e-4 for s, h in zip(spot_vals, hl_vals))

    # WP3 (zoom_only): both 0 during focus (at the waypoint right before zoom-out)
    assert spot_vals[-2] == pytest.approx(0.0, abs=1e-4)
    assert hl_vals[-2] == pytest.approx(0.0, abs=1e-4)


def test_lua_screen_focus_supports_per_waypoint_emphasis_and_shape_animation() -> None:
    """SilenceCut.lua must animate Width, Height, CornerRadius and support both spotlight + highlight chains."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    sf_start = lua_src.index("local function handle_apply_screen_focus")
    sf_end = lua_src.index("local function handle_remove_screen_focus", sf_start)
    sf_block = lua_src[sf_start:sf_end]
    assert "hasSpotlight" in sf_block
    assert "hasHighlight" in sf_block
    assert "kfs.spotlight_keyframes" in sf_block
    assert "kfs.highlight_keyframes" in sf_block
    assert "kfs.width_keyframes" in sf_block
    assert "kfs.height_keyframes" in sf_block
    assert "kfs.corner_radius_keyframes" in sf_block


def test_timestamp_pinned_keyframes_respect_exact_waypoint_times() -> None:
    """In timestamp_pinned mode, zoom/pan/emphasis arrive at each waypoint's exact time_sec."""
    params = ScreenFocusParams(
        timing_mode="timestamp_pinned",
        waypoints=[
            FocusWaypoint(
                x=0.25,
                y=0.30,
                zoom=2.2,
                hold_sec=0.5,
                time_sec=2.0,
                box_shape="rect",
                box_width=0.40,
                box_height=0.18,
                emphasis_mode="spotlight_dim",
            ),
            FocusWaypoint(
                x=0.75,
                y=0.60,
                zoom=2.5,
                hold_sec=0.5,
                time_sec=5.5,
                box_shape="circle",
                box_width=0.28,
                box_height=0.28,
                emphasis_mode="highlight_box",
            ),
        ],
        zoom_in_sec=0.5,
        zoom_out_sec=0.5,
        emphasis_mode="spotlight_dim",
        dim_opacity=0.62,
        highlight_opacity=0.95,
    )
    plan = build_screen_focus_keyframes(
        params, clip_duration_sec=10.0, fps=24.0, timeline_width=1920, timeline_height=1080
    )

    size_by_frame = {k["frame"]: k["value"] for k in plan["size_keyframes"]}
    spot_by_frame = {k["frame"]: k["value"] for k in plan["spotlight_keyframes"]}
    hl_by_frame = {k["frame"]: k["value"] for k in plan["highlight_keyframes"]}
    cr_by_frame = {k["frame"]: k["value"] for k in plan["corner_radius_keyframes"]}

    # Starts unzoomed at frame 0 and stays unzoomed until 1.5s (frame 36)
    assert size_by_frame[0] == pytest.approx(1.0, abs=1e-4)
    assert size_by_frame[36] == pytest.approx(1.0, abs=1e-4)
    # Arrives at WP1 at 2.0s (frame 48) with zoom 2.2, spotlight 0.62, highlight 0
    assert size_by_frame[48] == pytest.approx(2.2, abs=1e-4)
    assert spot_by_frame[48] == pytest.approx(0.62, abs=1e-4)
    assert hl_by_frame[48] == pytest.approx(0.0, abs=1e-4)
    # Arrives at WP2 at 5.5s (frame 132) with zoom 2.5, highlight 0.95, circle corner_radius 1.0
    assert size_by_frame[132] == pytest.approx(2.5, abs=1e-4)
    assert spot_by_frame[132] == pytest.approx(0.0, abs=1e-4)
    assert hl_by_frame[132] == pytest.approx(0.95, abs=1e-4)
    assert cr_by_frame[132] == pytest.approx(1.0, abs=1e-4)
    # Zooms out to 1.0x at 6.5s (frame 156) and stays 1.0x at clip end (frame 240)
    assert size_by_frame[156] == pytest.approx(1.0, abs=1e-4)
    assert size_by_frame[240] == pytest.approx(1.0, abs=1e-4)


def test_preview_video_endpoint_extracts_video_only_segment_and_streams_mp4(tmp_path) -> None:
    """POST /api/screen-focus/preview-video slices the marked video segment with NO audio and streams video/mp4."""
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(ffmpeg_bin).exists():
        pytest.skip("ffmpeg not installed")

    # Create a tiny 2.5s synthetic video WITH an audio track to verify audio is stripped (-an)
    src_mp4 = tmp_path / "source_clip.mp4"
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=24:duration=2.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2.5",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src_mp4),
        ],
        check=True,
        capture_output=True,
    )

    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(
            return_value={
                "timeline_fps": 24.0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "playhead_sec": 0.5,
                "has_mark_in_out": True,
                "mark_in_sec": 0.2,
                "mark_out_sec": 1.5,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "ScreenRec.mp4",
                        "file_path": str(src_mp4),
                        "tl_start": 0.0,
                        "tl_end": 2.0,
                        "source_start_sec": 0.3,
                        "in_marked_range": True,
                        "has_screen_focus": False,
                    }
                ],
            }
        )

        res = client.post(
            "/api/screen-focus/preview-video",
            json={"track_index": 2, "use_mark_in_out": True},
        )
        assert res.status_code == 200
        body = res.json()
        assert ".mp4?v=" in body["video_url"]
        assert body["duration_sec"] == pytest.approx(1.3, abs=0.1)
        assert body["clip_name"] == "ScreenRec.mp4"

        stream_path = body["video_url"].split("?")[0]
        vid_res = client.get(stream_path)
        assert vid_res.status_code == 200
        assert "video/mp4" in vid_res.headers.get("content-type", "")
        assert "no-store" in vid_res.headers.get("cache-control", "").lower()

        # Verify output MP4 has zero audio streams (video-only)
        ffprobe_bin = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
        if Path(ffprobe_bin).exists():
            out_file = tmp_path / "previews" / Path(stream_path).name
            probe = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-select_streams",
                    "a",
                    "-show_entries",
                    "stream=index",
                    "-of",
                    "csv=p=0",
                    str(out_file),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            assert probe.stdout.strip() == ""


def test_lua_screen_focus_context_exposes_source_start_sec() -> None:
    """handle_get_screen_focus_context in SilenceCut.lua must expose source_start_sec via GetLeftOffset."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    ctx_start = lua_src.index("local function handle_get_screen_focus_context")
    ctx_end = lua_src.index("local function handle_apply_screen_focus", ctx_start)
    ctx_block = lua_src[ctx_start:ctx_end]
    assert "GetLeftOffset" in ctx_block
    assert "source_start_sec" in ctx_block


def test_preview_video_handles_still_image_clip_on_timeline(tmp_path) -> None:
    """Still image clips on the timeline (.png/.jpg) produce a playable video-only MP4 for the marked duration."""
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(ffmpeg_bin).exists():
        pytest.skip("ffmpeg not installed")

    img_path = tmp_path / "gmail_slide.png"
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x183060:s=320x180",
            "-frames:v",
            "1",
            str(img_path),
        ],
        check=True,
        capture_output=True,
    )

    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(
            return_value={
                "timeline_fps": 24.0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "playhead_sec": 0.5,
                "has_mark_in_out": True,
                "mark_in_sec": 0.0,
                "mark_out_sec": 2.0,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "gmail_slide.png",
                        "file_path": str(img_path),
                        "tl_start": 0.0,
                        "tl_end": 5.0,
                        "source_start_sec": 0.0,
                        "in_marked_range": True,
                        "has_screen_focus": False,
                    }
                ],
            }
        )

        res = client.post(
            "/api/screen-focus/preview-video",
            json={"track_index": 3, "use_mark_in_out": True},
        )
        assert res.status_code == 200
        body = res.json()
        assert ".mp4?v=" in body["video_url"]
        assert body["duration_sec"] == pytest.approx(2.0, abs=0.1)
        stream_path = body["video_url"].split("?")[0]
        assert (tmp_path / "previews" / Path(stream_path).name).is_file()


def test_preview_video_handles_compound_clip_via_resolve_bridge_render(tmp_path) -> None:
    """Compound clips with empty file_path (like '1_1') render a video-only MP4 via Resolve bridge without 400 error."""
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(ffmpeg_bin).exists():
        pytest.skip("ffmpeg not installed")

    async def fake_execute(action: str, payload: dict):
        if action == "get_screen_focus_context":
            return {
                "timeline_fps": 24.0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "playhead_sec": 33.8,
                "has_mark_in_out": True,
                "mark_in_sec": 30.7,
                "mark_out_sec": 36.8,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "1_1",
                        "file_path": "",
                        "tl_start": 30.0,
                        "tl_end": 40.0,
                        "source_start_sec": 0.0,
                        "in_marked_range": True,
                        "has_screen_focus": False,
                    }
                ],
            }
        if action == "export_screen_focus_video_preview":
            out_dir = Path(payload["outputDir"])
            out_dir.mkdir(parents=True, exist_ok=True)
            rendered = out_dir / f"{payload['customName']}.mp4"
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=320x180:rate=24:duration=1.5",
                    "-an",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    str(rendered),
                ],
                check=True,
                capture_output=True,
            )
            return {"video_path": str(rendered), "rendered": True}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(side_effect=fake_execute)

        res = client.post(
            "/api/screen-focus/preview-video",
            json={"track_index": 3, "use_mark_in_out": True},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["clip_name"] == "1_1"
        assert body["duration_sec"] == pytest.approx(6.1, abs=0.1)
        assert ".mp4?v=" in body["video_url"]
        actions_called = [call.args[0] for call in mock_bm.execute_command.call_args_list]
        assert "export_screen_focus_video_preview" in actions_called


def test_lua_has_export_screen_focus_video_preview_handler() -> None:
    """SilenceCut.lua must define export_screen_focus_video_preview with video-only render, track solo & restore."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    assert "local function handle_export_screen_focus_video_preview" in lua_src
    assert 'action == "export_screen_focus_video_preview"' in lua_src
    fn_start = lua_src.index("local function handle_export_screen_focus_video_preview")
    fn_end = lua_src.index("\nlocal function ", fn_start + 50)
    fn_block = lua_src[fn_start:fn_end]
    assert "ExportVideo = true" in fn_block
    assert "ExportAudio = false" in fn_block
    assert "DeleteRenderJob" in fn_block
    assert "SetTrackEnable" in fn_block
    assert "orig_enabled" in fn_block


def test_preview_video_handles_odd_dimension_screenshot_without_500(tmp_path) -> None:
    """Odd-width screenshots (e.g. 321x181 dragged macOS capture) must scale to even H.264 dimensions without HTTP 500."""
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(ffmpeg_bin).exists():
        pytest.skip("ffmpeg not installed")

    odd_img = tmp_path / "Screenshot_odd.png"
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x224466:s=321x181",
            "-frames:v",
            "1",
            str(odd_img),
        ],
        check=True,
        capture_output=True,
    )

    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(
            return_value={
                "timeline_fps": 24.0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "playhead_sec": 0.5,
                "has_mark_in_out": True,
                "mark_in_sec": 0.0,
                "mark_out_sec": 1.5,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Screenshot_odd.png",
                        "file_path": str(odd_img),
                        "tl_start": 0.0,
                        "tl_end": 4.0,
                        "source_start_sec": 0.0,
                        "in_marked_range": True,
                        "has_screen_focus": False,
                    }
                ],
            }
        )

        res = client.post(
            "/api/screen-focus/preview-video",
            json={"track_index": 2, "use_mark_in_out": True},
        )
        assert res.status_code == 200
        body = res.json()
        assert ".mp4?v=" in body["video_url"]


def test_preview_video_falls_back_to_resolve_still_loop_on_macos_eperm_screenshot(tmp_path) -> None:
    """When a macOS NSIRD_screencaptureui screenshot is unreadable (EPERM) and Deliver fails, Tier 4 live-still fallback returns 200."""
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(ffmpeg_bin).exists():
        pytest.skip("ffmpeg not installed")

    locked_img = tmp_path / "Screenshot 2026-12-17 at 13.01.23.png"
    locked_img.write_bytes(b"placeholder")

    async def fake_execute(action: str, payload: dict):
        if action == "get_screen_focus_context":
            return {
                "timeline_fps": 24.0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "playhead_sec": 1.0,
                "has_mark_in_out": True,
                "mark_in_sec": 0.0,
                "mark_out_sec": 2.0,
                "items": [
                    {
                        "clip_index": 0,
                        "name": locked_img.name,
                        "file_path": str(locked_img),
                        "tl_start": 0.0,
                        "tl_end": 5.0,
                        "source_start_sec": 0.0,
                        "in_marked_range": True,
                        "has_screen_focus": False,
                    }
                ],
            }
        if action == "export_screen_focus_video_preview":
            raise RuntimeError("Resolve Deliver busy")
        if action == "export_frame_mask_stills":
            fg_out = Path(payload["fgPath"])
            fg_out.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=0x115533:s=320x180",
                    "-frames:v",
                    "1",
                    str(fg_out),
                ],
                check=True,
                capture_output=True,
            )
            return {"fg_exported": True}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
        patch("app.api.screen_focus_routes.is_readable_local_file", return_value=False),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(side_effect=fake_execute)

        res = client.post(
            "/api/screen-focus/preview-video",
            json={"track_index": 2, "use_mark_in_out": True},
        )
        assert res.status_code == 200
        body = res.json()
        assert ".mp4?v=" in body["video_url"]
        actions_called = [call.args[0] for call in mock_bm.execute_command.call_args_list]
        assert "export_screen_focus_video_preview" in actions_called
        assert "export_frame_mask_stills" in actions_called


def test_screen_focus_panel_svg_polyline_uses_numeric_viewbox() -> None:
    """ScreenFocusPanel.tsx must use viewBox='0 0 100 100' and numeric polyline points (no % units)."""
    tsx = (REPO_ROOT / "frontend" / "src" / "components" / "ScreenFocusPanel.tsx").read_text(
        encoding="utf-8"
    )
    assert 'viewBox="0 0 100 100"' in tsx
    assert 'vectorEffect="non-scaling-stroke"' in tsx
    assert "${wp.x * 100}%,${wp.y * 100}%" not in tsx


def test_lua_screen_focus_splices_upstream_of_frame_mask_cutout() -> None:
    """When Frame & Mask is present, Screen Focus must splice upstream of SilenceCut_FM_Cutout Foreground (input 2)
    so zoom, spotlight dim, and highlight box stay strictly clipped inside the macOS screen frame."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    sf_start = lua_src.index("local function handle_apply_screen_focus")
    sf_end = lua_src.index("local function handle_remove_screen_focus", sf_start)
    sf_block = lua_src[sf_start:sf_end]

    assert 'comp:FindTool("SilenceCut_FM_Cutout")' in sf_block
    assert "fm_cutout:FindMainInput(2)" in sf_block
    assert "target_downstream_in:ConnectTo(final_out)" in sf_block
    assert "m_out_in:ConnectTo(final_out)" not in sf_block


def test_lua_screen_focus_dim_and_border_bg_match_upstream_source_dimensions() -> None:
    """DimBG and BorderBG must match the upstream source/crop resolution (sf_w x sf_h) so Retina screenshots
    and cropped OBS recordings are covered edge-to-edge inside Frame & Mask without partial dim boxes."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    sf_start = lua_src.index("local function handle_apply_screen_focus")
    sf_end = lua_src.index("local function handle_remove_screen_focus", sf_start)
    sf_block = lua_src[sf_start:sf_end]

    assert 'comp:FindTool("SilenceCut_FM_SourceCrop")' in sf_block
    assert 'dim_bg:SetInput("Width", sf_w)' in sf_block
    assert 'dim_bg:SetInput("Height", sf_h)' in sf_block
    assert 'b_bg:SetInput("Width", sf_w)' in sf_block
    assert 'b_bg:SetInput("Height", sf_h)' in sf_block


def test_lua_remove_screen_focus_preserves_frame_mask_wiring() -> None:
    """Removing Screen Focus must reconnect downstream inputs (e.g. SilenceCut_FM_Cutout input 2)
    to SF's upstream via _find_downstream_inputs rather than blindly rewiring MediaOut1."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    rm_start = lua_src.index("local function _remove_screen_focus_nodes")
    rm_end = lua_src.index("local function _set_smooth_spline_keyframes", rm_start)
    rm_block = lua_src[rm_start:rm_end]

    assert "_find_downstream_inputs(comp, tail_sf)" in rm_block
    assert "d_in:ConnectTo(raw_up)" in rm_block


def test_lua_frame_mask_preserves_and_wraps_existing_screen_focus_nodes() -> None:
    """Frame & Mask tail detection, removal, and re-apply must preserve Screen Focus nodes cleanly
    inside the golden topology: FM_InnerXF -> [SilenceCut_SF_*] -> FM_Cutout -> ... -> MediaOut1."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")

    tail_start = lua_src.index("local function _find_frame_mask_tail")
    tail_end = lua_src.index("local function _remove_frame_mask_nodes", tail_start)
    tail_block = lua_src[tail_start:tail_end]
    assert tail_block.index('"SilenceCut_FM_Shadow"') < tail_block.index('"SilenceCut_FM_PlaceXF"')

    rm_fm_start = lua_src.index("local function _remove_frame_mask_nodes")
    rm_fm_end = lua_src.index("local function _get_edit_transform", rm_fm_start)
    rm_fm_block = lua_src[rm_fm_start:rm_fm_end]
    assert "SilenceCut_SF_" in rm_fm_block

    apply_fm_start = lua_src.index("local function handle_apply_frame_mask")
    apply_fm_end = lua_src.index("local function handle_remove_frame_mask", apply_fm_start)
    apply_fm_block = lua_src[apply_fm_start:apply_fm_end]
    assert "SilenceCut_SF_ZoomXF" in apply_fm_block


def test_lua_export_screen_focus_video_preview_bypasses_frame_mask_and_screen_focus() -> None:
    """Video preview render must temporarily bypass Frame & Mask outer placement and existing Screen Focus
    nodes (and restore them after) so preview coordinates align 1:1 with the macOS screen content."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    fn_start = lua_src.index("local function handle_export_screen_focus_video_preview")
    fn_end = lua_src.index("local function handle_apply_screen_focus", fn_start)
    fn_block = lua_src[fn_start:fn_end]

    assert "bypassed_comps" in fn_block
    assert "SilenceCut_FM_InnerXF" in fn_block
    assert "_find_screen_focus_tools" in fn_block
    assert "_restore_bypassed" in fn_block


def test_lua_screen_focus_context_exposes_source_dimensions() -> None:
    """handle_get_screen_focus_context must expose source_width and source_height (honoring FM_SourceCrop)."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")
    ctx_start = lua_src.index("local function handle_get_screen_focus_context")
    ctx_end = lua_src.index("local function handle_export_screen_focus_video_preview", ctx_start)
    ctx_block = lua_src[ctx_start:ctx_end]

    assert "source_width" in ctx_block
    assert "source_height" in ctx_block
    assert 'FindTool("SilenceCut_FM_SourceCrop")' in ctx_block


def test_preview_frame_strips_resolve_pillarbox_for_non_16x9_screenshot(tmp_path: Path) -> None:
    """Pull Frame must strip synthetic Resolve 16:9 pillarbox bars from a 2940x1912 screenshot still
    so the preview image matches Fusion MediaIn1 1:1 with zero horizontal offset."""
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    ffprobe_bin = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
    if not Path(ffmpeg_bin).exists() or not Path(ffprobe_bin).exists():
        pytest.skip("ffmpeg/ffprobe not installed")

    async def fake_execute(action: str, payload: dict):
        if action == "get_screen_focus_context":
            return {
                "timeline_fps": 24.0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "playhead_sec": 1.0,
                "has_mark_in_out": False,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Screenshot 2026-12-17 at 13.01.23.png",
                        "file_path": "",
                        "tl_start": 0.0,
                        "tl_end": 5.0,
                        "source_start_sec": 0.0,
                        "source_width": 2940,
                        "source_height": 1912,
                        "in_marked_range": True,
                        "has_screen_focus": False,
                    }
                ],
            }
        if action == "export_frame_mask_stills":
            fg_out = Path(payload["fgPath"])
            fg_out.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=0x1e293b:s=1920x1080",
                    "-frames:v",
                    "1",
                    str(fg_out),
                ],
                check=True,
                capture_output=True,
            )
            return {"fg_exported": True}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(side_effect=fake_execute)

        res = client.post(
            "/api/screen-focus/preview-frame",
            json={"track_index": 2, "use_mark_in_out": True},
        )
        assert res.status_code == 200
        body = res.json()
        stream_path = body["preview_url"].split("?")[0]
        saved_jpg = tmp_path / "previews" / Path(stream_path).name
        assert saved_jpg.is_file()

        probe = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=s=x:p=0",
                str(saved_jpg),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        w, h = [int(x) for x in probe.stdout.strip().split("x")]
        assert abs((w / h) - (2940.0 / 1912.0)) < 0.02
        assert w < 1900


def test_preview_video_strips_resolve_pillarbox_in_tier3_deliver_render(tmp_path: Path) -> None:
    """When Resolve Deliver renders a 1280x720 preview MP4 for a 2940x1912 screenshot,
    /preview-video must crop out synthetic pillarbox bars so the MP4 matches MediaIn1 aspect 1:1."""
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    ffprobe_bin = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
    if not Path(ffmpeg_bin).exists() or not Path(ffprobe_bin).exists():
        pytest.skip("ffmpeg/ffprobe not installed")

    async def fake_execute(action: str, payload: dict):
        if action == "get_screen_focus_context":
            return {
                "timeline_fps": 24.0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "playhead_sec": 1.0,
                "has_mark_in_out": True,
                "mark_in_sec": 0.0,
                "mark_out_sec": 2.0,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Screenshot 2026-12-17 at 13.01.23.png",
                        "file_path": "/var/folders/locked/NSIRD_screencaptureui/Screenshot.png",
                        "tl_start": 0.0,
                        "tl_end": 5.0,
                        "source_start_sec": 0.0,
                        "source_width": 2940,
                        "source_height": 1912,
                        "in_marked_range": True,
                        "has_screen_focus": False,
                    }
                ],
            }
        if action == "export_screen_focus_video_preview":
            out_dir = Path(payload["outputDir"])
            out_dir.mkdir(parents=True, exist_ok=True)
            rendered = out_dir / f"{payload['customName']}.mp4"
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=1280x720:rate=24:duration=1.0",
                    "-an",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    str(rendered),
                ],
                check=True,
                capture_output=True,
            )
            return {"video_path": str(rendered), "rendered": True}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
        patch("app.api.screen_focus_routes.is_readable_local_file", return_value=False),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(side_effect=fake_execute)

        res = client.post(
            "/api/screen-focus/preview-video",
            json={"track_index": 2, "use_mark_in_out": True},
        )
        assert res.status_code == 200
        body = res.json()
        stream_path = body["video_url"].split("?")[0]
        saved_mp4 = tmp_path / "previews" / Path(stream_path).name
        assert saved_mp4.is_file()

        probe = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=s=x:p=0",
                str(saved_mp4),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        w, h = [int(x) for x in probe.stdout.strip().split("x")]
        assert abs((w / h) - (2940.0 / 1912.0)) < 0.02
        assert w < 1260


def test_screen_focus_panel_sizes_stage_to_loaded_media_aspect_ratio() -> None:
    """ScreenFocusPanel.tsx must size stageRef to the loaded media's natural aspect ratio (stageW / stageH)
    with no object-contain pillarboxing so interactive waypoint coordinates match Fusion 1:1."""
    tsx = (REPO_ROOT / "frontend" / "src" / "components" / "ScreenFocusPanel.tsx").read_text(
        encoding="utf-8"
    )
    assert "stageMediaDims" in tsx
    assert "videoWidth" in tsx
    assert "naturalWidth" in tsx
    assert "aspectRatio: `${stageW} / ${stageH}`" in tsx
    assert "object-contain" not in tsx


def test_default_waypoint_zoom_is_1_60x_across_schema_presets_and_ui() -> None:
    """All default waypoints across FocusWaypoint, ScreenFocusParams, built-in presets, and UI must default to 1.60x."""
    from app.core.screen_focus_engine import SCREEN_FOCUS_PRESETS

    assert FocusWaypoint().zoom == pytest.approx(1.6, abs=1e-4)
    for wp in ScreenFocusParams().waypoints:
        assert wp.zoom == pytest.approx(1.6, abs=1e-4)
    for preset in SCREEN_FOCUS_PRESETS:
        for wp in preset.params.waypoints:
            assert wp.zoom == pytest.approx(1.6, abs=1e-4), f"Preset {preset.id} waypoint zoom != 1.60x"

    tsx = (REPO_ROOT / "frontend" / "src" / "components" / "ScreenFocusPanel.tsx").read_text(
        encoding="utf-8"
    )
    assert "{ x: 0.26, y: 0.34, zoom: 1.6, hold_sec: 0.35 }" in tsx
    assert "{ x: 0.72, y: 0.34, zoom: 1.6, hold_sec: 0.35 }" in tsx


def test_sfx_offsets_sync_to_single_middle_pinned_waypoint(tmp_path: Path) -> None:
    """A single waypoint pinned in the middle of a 10s clip must place Zoom-In and Zoom-Out SFX
    right at the middle zoom-in/zoom-out timestamps — NOT at 0.0s and clip end."""
    params = ScreenFocusParams(
        timing_mode="timestamp_pinned",
        waypoints=[
            FocusWaypoint(x=0.5, y=0.5, zoom=1.6, hold_sec=0.35, time_sec=5.0),
        ],
        zoom_in_sec=0.5,
        pan_sec=1.4,
        zoom_out_sec=0.5,
        sfx_preset="soft_whoosh",
    )
    plan = build_screen_focus_keyframes(params, clip_duration_sec=10.0, fps=24.0)

    assert plan["zoom_in_start_sec"] == pytest.approx(4.5, abs=0.01)
    assert plan["zoom_out_start_sec"] == pytest.approx(5.35, abs=0.01)
    assert plan["pan_sec"] == pytest.approx(0.0, abs=0.01)

    cues = ensure_screen_focus_sfx_files(
        tmp_path / "sfx",
        preset_id="soft_whoosh",
        zoom_in_sec=plan["zoom_in_sec"],
        pan_sec=plan["pan_sec"],
        zoom_out_sec=plan["zoom_out_sec"],
        total_duration_sec=10.0,
        zoom_in_start_sec=plan["zoom_in_start_sec"],
        pan_start_sec=plan["pan_start_sec"],
        zoom_out_start_sec=plan["zoom_out_start_sec"],
    )
    phases = {c["phase"]: c for c in cues}
    assert set(phases.keys()) == {"zoom_in", "zoom_out"}
    assert phases["zoom_in"]["offset_sec"] == pytest.approx(4.5, abs=0.01)
    assert phases["zoom_out"]["offset_sec"] == pytest.approx(5.35, abs=0.01)


def test_sfx_offsets_sync_to_multi_middle_pinned_waypoints(tmp_path: Path) -> None:
    """Two waypoints pinned in the middle (3.0s and 6.0s of a 10s clip) must align zoom_in, pan, and zoom_out SFX."""
    params = ScreenFocusParams(
        timing_mode="timestamp_pinned",
        waypoints=[
            FocusWaypoint(x=0.3, y=0.4, zoom=1.6, hold_sec=0.35, time_sec=3.0),
            FocusWaypoint(x=0.7, y=0.6, zoom=1.6, hold_sec=0.35, time_sec=6.0),
        ],
        zoom_in_sec=0.5,
        zoom_out_sec=0.5,
        sfx_preset="soft_whoosh",
    )
    plan = build_screen_focus_keyframes(params, clip_duration_sec=10.0, fps=24.0)

    assert plan["zoom_in_start_sec"] == pytest.approx(2.5, abs=0.01)
    assert plan["pan_start_sec"] == pytest.approx(3.35, abs=0.01)
    assert plan["zoom_out_start_sec"] == pytest.approx(6.35, abs=0.01)

    cues = ensure_screen_focus_sfx_files(
        tmp_path / "sfx",
        preset_id="soft_whoosh",
        zoom_in_sec=plan["zoom_in_sec"],
        pan_sec=plan["pan_sec"],
        zoom_out_sec=plan["zoom_out_sec"],
        total_duration_sec=10.0,
        zoom_in_start_sec=plan["zoom_in_start_sec"],
        pan_start_sec=plan["pan_start_sec"],
        zoom_out_start_sec=plan["zoom_out_start_sec"],
    )
    phases = {c["phase"]: c for c in cues}
    assert set(phases.keys()) == {"zoom_in", "pan", "zoom_out"}
    assert phases["zoom_in"]["offset_sec"] == pytest.approx(2.5, abs=0.01)
    assert phases["pan"]["offset_sec"] == pytest.approx(3.35, abs=0.01)
    assert phases["zoom_out"]["offset_sec"] == pytest.approx(6.35, abs=0.01)


def test_apply_route_sends_middle_pinned_sfx_offsets_to_resolve(tmp_path: Path) -> None:
    """POST /api/screen-focus/apply must pass exact middle-pinned SFX offsets (not 0.0 / clip end) to Resolve."""
    with (
        patch("app.api.screen_focus_routes.bridge_manager") as mock_bm,
        patch("app.api.screen_focus_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.status.return_value = {"timeline_fps": 24.0}
        mock_bm.execute_command = AsyncMock(
            return_value={
                "status": "ok",
                "applied_clips": 1,
                "sfx_clips_added": 2,
                "project_saved": True,
            }
        )

        res = client.post(
            "/api/screen-focus/apply",
            json={
                "source_mode": "timeline_clip",
                "track_index": 2,
                "audio_track_index": 3,
                "use_mark_in_out": False,
                "duration_sec": 10.0,
                "params": {
                    "timing_mode": "timestamp_pinned",
                    "waypoints": [
                        {"x": 0.5, "y": 0.5, "zoom": 1.6, "hold_sec": 0.35, "time_sec": 5.0}
                    ],
                    "zoom_in_sec": 0.5,
                    "zoom_out_sec": 0.5,
                    "sfx_preset": "soft_whoosh",
                    "sfx_muted": False,
                },
            },
        )
        assert res.status_code == 200
        sent = mock_bm.execute_command.call_args.args[1]
        cues = {c["phase"]: c for c in sent["sfxCues"]}
        assert set(cues.keys()) == {"zoom_in", "zoom_out"}
        assert cues["zoom_in"]["offset_sec"] == pytest.approx(4.5, abs=0.01)
        assert cues["zoom_out"]["offset_sec"] == pytest.approx(5.35, abs=0.01)

