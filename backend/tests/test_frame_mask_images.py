"""Tests for Frame & Mask v2.5.1: still image & macOS screenshot support (NSIRD_screencaptureui EPERM fallback)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
from fastapi.testclient import TestClient

from app.config import REPO_ROOT
from app.core.frame_mask_engine import (
    extract_preview_frame_jpg,
    is_readable_local_file,
    is_still_image_path,
    strip_timeline_letterbox_jpg,
)
from app.main import app


def _probe_dims(path: Path) -> tuple[int, int]:
    ffprobe = shutil.which("ffprobe")
    assert ffprobe, "ffprobe must be installed"
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=s=x:p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0
    w_str, h_str = proc.stdout.strip().splitlines()[0].split("x", 1)
    return int(w_str), int(h_str)


def _write_test_png(path: Path, w: int = 320, h: int = 208) -> None:
    arr = np.full((h, w, 3), 140, dtype=np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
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
            str(path),
        ],
        input=arr.tobytes(),
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0 and path.is_file()


def test_is_still_image_path_detection() -> None:
    assert is_still_image_path("Screenshot 2026-12-17 at 13.01.23.png")
    assert is_still_image_path("/tmp/photo.JPG")
    assert is_still_image_path("/tmp/screen.heic")
    assert is_still_image_path("/tmp/slide.webp")
    assert not is_still_image_path("/tmp/recording.mov")
    assert not is_still_image_path("/tmp/clip.mp4")
    assert not is_still_image_path("")


def test_is_readable_local_file_catches_eperm(tmp_path: Path) -> None:
    f = tmp_path / "Screenshot.png"
    f.write_bytes(b"fake")
    assert is_readable_local_file(f) is True

    with patch.object(Path, "open", side_effect=PermissionError("Operation not permitted")):
        assert is_readable_local_file(f) is False


def test_extract_preview_frame_jpg_handles_png_without_seek_failure(tmp_path: Path) -> None:
    png = tmp_path / "Screenshot 2026-12-17 at 13.01.23.png"
    out = tmp_path / "preview.jpg"
    _write_test_png(png, 320, 208)

    # Even with a non-zero sample_sec (as happens when a screenshot sits at 45s on the timeline),
    # still image extraction must succeed without seeking past frame 0.
    res = extract_preview_frame_jpg(png, sample_sec=45.0, output_path=out)
    assert res == out
    assert out.is_file() and out.stat().st_size > 0


def test_strip_timeline_letterbox_jpg_removes_resolve_pillarbox_and_letterbox(tmp_path: Path) -> None:
    # 1. Pillarboxed 2940x1912 macOS screenshot exported by Resolve inside a 1920x1080 still
    pillar_jpg = tmp_path / "pillar.jpg"
    _write_test_png(pillar_jpg, 1920, 1080)
    changed = strip_timeline_letterbox_jpg(pillar_jpg, 2940, 1912, 1920, 1080)
    assert changed is True
    w, h = _probe_dims(pillar_jpg)
    assert h == 1080
    assert abs((w / h) - (2940 / 1912)) < 0.005

    # 2. Letterboxed 3840x1080 ultrawide clip exported inside a 1920x1080 still
    letter_jpg = tmp_path / "letter.jpg"
    _write_test_png(letter_jpg, 1920, 1080)
    changed_lb = strip_timeline_letterbox_jpg(letter_jpg, 3840, 1080, 1920, 1080)
    assert changed_lb is True
    lw, lh = _probe_dims(letter_jpg)
    assert lw == 1920
    assert lh == 540

    # 3. Native 16:9 clip inside 1920x1080 still should be left untouched
    same_jpg = tmp_path / "same.jpg"
    _write_test_png(same_jpg, 640, 360)
    assert strip_timeline_letterbox_jpg(same_jpg, 1920, 1080, 1920, 1080) is False
    assert _probe_dims(same_jpg) == (640, 360)


def test_preview_frame_falls_back_to_resolve_still_on_macos_screenshot_eperm(tmp_path: Path) -> None:
    """When a dragged macOS screenshot lives in TemporaryItems/NSIRD_screencaptureui_* and triggers
    Operation not permitted, Frame & Mask must fall back seamlessly to Resolve export_frame_mask_stills
    AND strip the synthetic timeline pillarbox bars so Preview matches Fusion MediaIn1 1:1."""
    client = TestClient(app)
    sandboxed_path = "/var/folders/7k/fake/T/TemporaryItems/NSIRD_screencaptureui_zGPzyx/Screenshot 2026-12-17 at 13.01.23.png"
    exported_fg_path: list[Path] = []

    async def _fake_execute(action: str, payload: dict):
        if action == "get_frame_mask_context":
            return {
                "project_name": "Demo",
                "timeline_name": "Timeline 1",
                "timeline_fps": 30.0,
                "timeline_start_frame": 0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "track_index": 2,
                "bg_track_index": 1,
                "video_track_count": 3,
                "playhead_sec": 5.0,
                "has_mark_in_out": False,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Screenshot 2026-12-17 at 13.01.23.png",
                        "file_path": sandboxed_path,
                        "tl_start": 0.0,
                        "tl_end": 10.0,
                        "src_start_frame": 0,
                        "src_end_frame": 300,
                        "clip_fps": 30.0,
                        "source_width": 2560,
                        "source_height": 1664,
                        "in_marked_range": True,
                        "has_fusion_comp": False,
                        "has_frame_mask": False,
                        "is_image": True,
                    }
                ],
                "bg_clip": None,
            }
        if action == "export_frame_mask_stills":
            fg_path = Path(payload["fgPath"])
            exported_fg_path.append(fg_path)
            _write_test_png(fg_path, 320, 180)
            return {"fg_exported": True, "bg_exported": False}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.frame_mask_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.frame_mask_routes.bridge_manager.execute_command", new=AsyncMock(side_effect=_fake_execute)),
        patch("app.api.frame_mask_routes.get_project_media_dir", return_value=tmp_path),
    ):
        # 1. Context reports is_image=True and true 2560x1664 resolution
        ctx_res = client.get("/api/frame-mask/context?track_index=2&bg_track_index=1")
        assert ctx_res.status_code == 200
        ctx_data = ctx_res.json()
        assert ctx_data["clips"][0]["is_image"] is True
        assert ctx_data["clips"][0]["source_width"] == 2560
        assert ctx_data["clips"][0]["source_height"] == 1664

        # 2. Preview-frame falls back to Resolve still export AND strips synthetic 16:9 pillarbox bars
        prev_res = client.post(
            "/api/frame-mask/preview-frame",
            json={
                "track_index": 2,
                "bg_track_index": 1,
                "use_mark_in_out": False,
                "include_background": False,
            },
        )
        assert prev_res.status_code == 200, prev_res.text
        prev_data = prev_res.json()
        assert prev_data["fg_clip_name"] == "Screenshot 2026-12-17 at 13.01.23.png"
        assert prev_data["fg_preview_url"].startswith("/api/frame-mask/preview/")
        assert len(exported_fg_path) == 1
        w, h = _probe_dims(exported_fg_path[0])
        assert h == 180
        assert w < 320
        assert abs((w / h) - (2560 / 1664)) < 0.02


def test_lua_frame_mask_still_image_contract() -> None:
    lua_src = (REPO_ROOT / "resolve" / "scripts" / "SilenceCut.lua").read_text(encoding="utf-8")
    assert "is_image = is_still_img" in lua_src
    assert "if clip_src_crop_enabled or is_still_img or (fit_to_source" in lua_src
