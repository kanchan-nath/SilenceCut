"""Tests for FaceCam Pro v2.5.0: OBS 4K ROI crop, Frame & Mask subject auto-detect, and Compound Clip support."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
from fastapi.testclient import TestClient

from app.config import REPO_ROOT
from app.core.facecam_analyzer import (
    analyze_rgb_frames,
    crop_rgb_frames,
    detect_non_black_subject_box,
    load_still_frames_rgb,
)
from app.core.facecam_engine import (
    _build_crop_and_scale_vf,
    render_before_after_preview_from_still,
)
from app.core.facecam_schemas import FacecamCropRegion
from app.main import app


def _write_rgb_png(arr_f32: np.ndarray, out_path: Path) -> None:
    """Write a float32 [0,1] (H,W,3) array to PNG using FFmpeg (no Pillow dependency)."""
    h, w, _ = arr_f32.shape
    raw_bytes = (np.clip(arr_f32, 0.0, 1.0) * 255.0).astype(np.uint8).tobytes()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin = shutil.which("ffmpeg")
    assert ffmpeg_bin, "ffmpeg must be installed"
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{w}x{h}",
            "-i",
            "pipe:0",
            str(out_path),
        ],
        input=raw_bytes,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0 and out_path.is_file(), proc.stderr.decode("utf-8", errors="ignore")


def _probe_image_width(path: Path) -> int:
    ffprobe_bin = shutil.which("ffprobe")
    assert ffprobe_bin, "ffprobe must be installed"
    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return int((proc.stdout or "0").strip())


def _make_obs_split_frame(w: int = 320, h: int = 180) -> np.ndarray:
    """Left half = warm FaceCam skin tone, right half = bright cool screen capture."""
    frame = np.zeros((h, w, 3), dtype=np.float32)
    frame[:, : w // 2, 0] = 0.65
    frame[:, : w // 2, 1] = 0.48
    frame[:, : w // 2, 2] = 0.38
    frame[:, w // 2 :, 0] = 0.85
    frame[:, w // 2 :, 1] = 0.90
    frame[:, w // 2 :, 2] = 0.95
    return frame


def _make_masked_bubble_frame(w: int = 320, h: int = 180) -> np.ndarray:
    """Pure black canvas with a warm lit FaceCam subject in bottom-right corner (Frame & Mask)."""
    frame = np.zeros((h, w, 3), dtype=np.float32)
    frame[90:162, 200:296, 0] = 0.62
    frame[90:162, 200:296, 1] = 0.47
    frame[90:162, 200:296, 2] = 0.37
    return frame


def test_crop_region_clamping_and_full_frame() -> None:
    full = FacecamCropRegion(x=0.0, y=0.0, w=1.0, h=1.0)
    assert full.is_full_frame()

    half = FacecamCropRegion(x=0.0, y=0.0, w=0.5, h=1.0)
    assert not half.is_full_frame()

    clamped = FacecamCropRegion(x=0.9, y=0.9, w=0.5, h=0.5).clamped()
    assert clamped.x + clamped.w <= 1.0 + 1e-6
    assert clamped.y + clamped.h <= 1.0 + 1e-6


def test_crop_rgb_frames_isolates_obs_left_half() -> None:
    frame = _make_obs_split_frame()
    left_crop = FacecamCropRegion(x=0.0, y=0.0, w=0.5, h=1.0)
    cropped = crop_rgb_frames([frame], left_crop)
    assert len(cropped) == 1
    assert cropped[0].shape == (180, 160, 3)

    tel_full = analyze_rgb_frames([frame])
    tel_left = analyze_rgb_frames(cropped)
    # Left-half FaceCam is noticeably darker than the bright right-half screen capture
    assert tel_left.luma_mean < tel_full.luma_mean - 0.15


def test_detect_non_black_subject_box_and_ignore_black_border() -> None:
    masked = _make_masked_bubble_frame()
    box = detect_non_black_subject_box([masked])
    assert box is not None
    assert 0.55 <= box.x <= 0.65
    assert 0.45 <= box.y <= 0.55
    assert 0.25 <= box.w <= 0.38
    assert 0.35 <= box.h <= 0.48

    # Full-frame bright image returns None (no black surround)
    full_lit = _make_obs_split_frame()
    assert detect_non_black_subject_box([full_lit]) is None

    # Ignoring black border prevents black surround from dragging luma_mean down
    tel_with_black = analyze_rgb_frames([masked], ignore_black_border=False)
    tel_ignored = analyze_rgb_frames([masked], ignore_black_border=True)
    assert tel_with_black.luma_mean < 0.15
    assert tel_ignored.luma_mean > 0.45


def test_load_still_frames_rgb_and_render_preview_from_still(tmp_path: Path) -> None:
    still = tmp_path / "masked_still.png"
    _write_rgb_png(_make_masked_bubble_frame(320, 180), still)

    loaded = load_still_frames_rgb([still], target_width=320)
    assert len(loaded) == 1
    assert loaded[0].shape == (180, 320, 3)

    raw_out = tmp_path / "raw.jpg"
    enh_out = tmp_path / "enh.jpg"
    full_out = tmp_path / "full.jpg"
    crop = FacecamCropRegion(x=0.6, y=0.48, w=0.35, h=0.45)

    render_before_after_preview_from_still(
        still_path=still,
        raw_out=raw_out,
        enhanced_out=enh_out,
        filter_chain="",
        max_width=480,
        crop_region=crop,
        full_raw_out=full_out,
    )
    assert raw_out.is_file()
    assert enh_out.is_file()
    assert full_out.is_file()
    assert _probe_image_width(raw_out) < _probe_image_width(full_out)


def test_build_crop_and_scale_vf() -> None:
    assert _build_crop_and_scale_vf(None, 960) == "scale='min(960,iw)':-2"
    assert _build_crop_and_scale_vf(FacecamCropRegion(), 960) == "scale='min(960,iw)':-2"
    vf = _build_crop_and_scale_vf(FacecamCropRegion(x=0.0, y=0.0, w=0.5, h=1.0), 960)
    assert vf.startswith("crop=iw*0.50000:ih*1.00000:iw*0.00000:ih*0.00000,scale=")


def test_compound_clip_analyze_and_apply_forces_mode_a(tmp_path: Path) -> None:
    client = TestClient(app)

    async def _fake_execute(action: str, payload: dict):
        if action == "get_facecam_context":
            return {
                "timeline_name": "TestTL",
                "timeline_fps": 30.0,
                "timeline_start_frame": 0,
                "track_index": 2,
                "video_track_count": 3,
                "has_mark_in_out": False,
                "mark_in_sec": None,
                "mark_out_sec": None,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Compound Clip 1",
                        "file_path": "",
                        "tl_start": 0.0,
                        "tl_end": 12.0,
                        "src_start_frame": 0,
                        "src_end_frame": 360,
                        "clip_fps": 30.0,
                        "in_marked_range": True,
                        "is_compound_clip": True,
                        "has_frame_mask": True,
                    }
                ],
            }
        if action == "export_facecam_stills":
            exported = []
            arr = _make_masked_bubble_frame(320, 180)
            for out_p in payload["outputPaths"]:
                p = Path(out_p)
                _write_rgb_png(arr, p)
                exported.append(str(p))
            return {"exported_paths": exported, "exported_count": len(exported), "track_index": 2}
        if action == "apply_facecam_color_grade":
            assert payload["trackIndex"] == 2
            assert payload["clipIndices"] == []  # entire_track
            assert payload["lutPath"].endswith(".cube")
            return {"applied_clips": 1, "lut_applied": 1, "cdl_applied": 0}
        raise AssertionError(f"Unexpected bridge action: {action}")

    with (
        patch("app.api.facecam_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.facecam_routes.bridge_manager.execute_command", new=AsyncMock(side_effect=_fake_execute)),
        patch("app.api.facecam_routes.get_project_media_dir", return_value=tmp_path),
    ):
        # 1. Context reports compound clip + frame mask
        ctx_res = client.get("/api/facecam/context?track_index=2")
        assert ctx_res.status_code == 200
        ctx_data = ctx_res.json()
        assert ctx_data["clips"][0]["is_compound_clip"] is True
        assert ctx_data["clips"][0]["has_frame_mask"] is True

        # 2. Analyze succeeds on Compound Clip even if mode="ffmpeg_lowlight" was requested
        ana_res = client.post(
            "/api/facecam/analyze",
            json={
                "source_mode": "resolve_timeline",
                "track_index": 2,
                "use_mark_in_out": False,
                "overrides": {
                    "preset_id": "crisp_studio",
                    "mode": "ffmpeg_lowlight",
                    "auto_lighting": True,
                },
            },
        )
        assert ana_res.status_code == 200, ana_res.text
        ana_data = ana_res.json()
        assert ana_data["is_compound_source"] is True
        assert ana_data["effective_mode"] == "resolve_color_page"
        assert ana_data["detected_subject_box"] is not None
        assert ana_data["full_frame_preview_url"] is not None
        # Luma reflects the lit masked subject (~0.5), not the black surround
        assert ana_data["telemetry"]["luma_mean"] > 0.45

        # 3. Apply forces Mode A Color Page 3D LUT across entire track
        app_res = client.post(
            "/api/facecam/apply",
            json={
                "job_id": ana_data["job_id"],
                "source_mode": "resolve_timeline",
                "source_track_index": 2,
                "target_video_track": 3,
                "use_mark_in_out": False,
                "apply_scope": "entire_track",
                "overrides": {
                    "preset_id": "crisp_studio",
                    "mode": "ffmpeg_lowlight",
                    "auto_lighting": True,
                },
                "timeline_fps": 30.0,
            },
        )
        assert app_res.status_code == 200, app_res.text
        app_data = app_res.json()
        assert app_data["effective_mode"] == "resolve_color_page"
        assert app_data["is_compound_source"] is True
        assert app_data["applied_clips"] == 1
        assert app_data["lut_applied_clips"] == 1


def test_lua_bridge_facecam_compound_contract() -> None:
    lua_src = (REPO_ROOT / "resolve" / "scripts" / "SilenceCut.lua").read_text(encoding="utf-8")
    assert "is_compound_clip = is_compound" in lua_src
    assert "has_frame_mask = has_fm" in lua_src
    assert "local function handle_export_facecam_stills(payload)" in lua_src
    assert 'elseif action == "export_facecam_stills" then' in lua_src
