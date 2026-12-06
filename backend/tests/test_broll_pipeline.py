"""Unit and FastAPI integration tests for Tab 7 (Auto B-Roll Timeline Placement)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.broll_routes import router as broll_router
from app.core.broll_engine import (
    match_broll_clips,
    parse_broll_manifest,
    parse_timestamp_to_seconds,
    scan_broll_folder,
)
from app.core.broll_schemas import BrollVideoAsset

_broll_app = FastAPI()
_broll_app.include_router(broll_router)


def _make_test_mp4(dest: Path, *, duration_sec: float = 4.0, with_audio: bool = True) -> Path:
    """Generate a tiny real MP4 clip using ffmpeg so ffprobe and file routes are tested end-to-end."""
    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x1e293b:s=320x180:r=24:d={duration_sec}",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration_sec}"]
    cmd += [
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "ultrafast",
    ]
    if with_audio:
        cmd += ["-c:a", "aac", "-shortest"]
    else:
        cmd += ["-an"]
    cmd.append(str(dest))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"ffmpeg failed: {proc.stderr}"
    return dest


# ---------------------------------------------------------------------------
# Timestamp & Universal JSON Manifest Parsing Tests
# ---------------------------------------------------------------------------


def test_parse_timestamp_formats():
    assert parse_timestamp_to_seconds("00:00:02,400") == 2.4
    assert parse_timestamp_to_seconds("00:01:12.500") == 72.5
    assert parse_timestamp_to_seconds("01:05.25") == 65.25
    assert parse_timestamp_to_seconds("02:10") == 130.0
    assert parse_timestamp_to_seconds(14.75) == 14.75
    assert parse_timestamp_to_seconds("8.5s") == 8.5
    with pytest.raises(ValueError):
        parse_timestamp_to_seconds(-1.0)
    with pytest.raises(ValueError):
        parse_timestamp_to_seconds("not_a_timestamp")


def test_parse_flow_broll_director_schema():
    raw = json.dumps(
        {
            "schema_version": "1.0",
            "project_format": "16:9",
            "total_clips": 2,
            "audio_policy": "sfx_only_no_music",
            "clips": [
                {
                    "id": 2,
                    "title": "02_second_clip",
                    "filename": "02_second_clip.mp4",
                    "start": "00:00:15,000",
                    "end": "00:00:20,500",
                    "start_seconds": 15.0,
                    "end_seconds": 20.5,
                    "duration_seconds": 5.5,
                    "style": "3D and Process Flow",
                    "sfx_enabled": True,
                    "music_allowed": False,
                    "spoken_cue": "Second beat",
                },
                {
                    "id": 1,
                    "title": "01_first_clip",
                    "filename": "01_first_clip.mp4",
                    "start": "00:00:02,400",
                    "end": "00:00:07,800",
                    "start_seconds": 2.4,
                    "end_seconds": 7.8,
                    "duration_seconds": 5.4,
                    "style": "Kinetic Typography",
                    "spoken_cue": "First beat",
                },
            ],
        }
    )
    res = parse_broll_manifest(raw)
    assert res.detected_format == "flow_broll_director"
    assert res.project_format == "16:9"
    assert res.audio_policy == "sfx_only_no_music"
    assert res.total_clips == 2
    # Must be sorted chronologically
    assert [c.id for c in res.clips] == [1, 2]
    assert res.clips[0].start_sec == 2.4
    assert res.clips[0].duration_sec == 5.4
    assert res.warnings == []


def test_parse_flow_omni_array_inside_markdown_fence():
    raw = """Here is your manifest:
```json
[
  {
    "title": "01_kinetic_hook.mp4",
    "start": "00:00:02,400",
    "end": "00:00:07,200",
    "style": "kinetic-typography"
  },
  {
    "title": "02_product_zoom.mp4",
    "start": "00:00:12,000",
    "end": "00:00:17,000",
    "style": "product-demo"
  }
]
```
"""
    res = parse_broll_manifest(raw)
    assert res.detected_format == "flow_omni_array"
    assert res.total_clips == 2
    assert res.clips[0].title == "01_kinetic_hook"
    assert res.clips[0].filename == "01_kinetic_hook.mp4"
    assert res.clips[0].duration_sec == 4.8


def test_parse_custom_brolls_schema_and_overlap_warning():
    raw = json.dumps(
        {
            "version": 1,
            "brolls": [
                {"id": 1, "start": "00:10.0", "end": "00:16.0", "label": "Server rack", "prompt": "Glow"},
                {"id": 2, "start": "00:14.0", "end": "00:18.0", "label": "Laptop code"},
            ],
        }
    )
    res = parse_broll_manifest(raw)
    assert res.detected_format == "silencecut_brolls"
    assert res.total_clips == 2
    assert any("Overlap detected" in w for w in res.warnings)


def test_parse_invalid_json_raises():
    with pytest.raises(ValueError, match="Invalid JSON"):
        parse_broll_manifest("{not valid json")
    with pytest.raises(ValueError, match="missing a 'start'"):
        parse_broll_manifest(json.dumps([{"title": "no_time"}]))


# ---------------------------------------------------------------------------
# 4-Tier Matching, Trimming & Overlap Clamping Tests
# ---------------------------------------------------------------------------


def test_four_tier_matcher_and_clamping():
    manifest = parse_broll_manifest(
        json.dumps(
            [
                {"title": "01_exact_match.mp4", "start": "00:00:02,000", "end": "00:00:05,000"},
                {"title": "02_slug_match", "start": "00:00:06,000", "end": "00:00:12,000"},
                {"title": "03a_subclip_index", "start": "00:00:10,000", "end": "00:00:14,000"},
                {"title": "04_random_flow", "start": "00:00:18,000", "end": "00:00:22,000"},
            ]
        )
    )

    videos = [
        BrollVideoAsset(
            filename="01_exact_match.mp4",
            stem="01_exact_match",
            file_path="/tmp/01_exact_match.mp4",
            duration_sec=8.0,
            fps=24.0,
            width=1920,
            height=1080,
            has_audio=True,
        ),
        BrollVideoAsset(
            filename="02-slug-match.mov",
            stem="02-slug-match",
            file_path="/tmp/02-slug-match.mov",
            duration_sec=8.0,
            fps=24.0,
            width=1920,
            height=1080,
            has_audio=True,
        ),
        BrollVideoAsset(
            filename="03a_anything_else.mp4",
            stem="03a_anything_else",
            file_path="/tmp/03a_anything_else.mp4",
            duration_sec=6.0,
            fps=24.0,
            width=1920,
            height=1080,
            has_audio=False,
        ),
        BrollVideoAsset(
            filename="Veo_random_download_xyz.mp4",
            stem="Veo_random_download_xyz",
            file_path="/tmp/Veo_random_download_xyz.mp4",
            duration_sec=5.0,
            fps=24.0,
            width=1920,
            height=1080,
            has_audio=True,
        ),
    ]

    plan = match_broll_clips(
        manifest.clips,
        videos,
        allow_order_fallback=True,
        trim_to_end=True,
        prevent_overlap=True,
    )
    assert plan.matched_count == 4
    assert plan.unmatched_count == 0
    assert [it.match_method for it in plan.items] == [
        "exact_filename",
        "slug",
        "index_prefix",
        "order_fallback",
    ]
    # Clip 1: 8s video trimmed to 3.0s window
    assert plan.items[0].effective_duration_sec == 3.0
    assert plan.items[0].trimmed_to_window is True
    # Clip 2: starts at 6.0, ends at 12.0, but Clip 3 starts at 10.0 -> clamped to 4.0s!
    assert plan.items[1].effective_duration_sec == 4.0
    assert plan.items[1].clamped_for_overlap is True


# ---------------------------------------------------------------------------
# Folder Scan, Upload, Preview & Resolve Apply API Integration Tests
# ---------------------------------------------------------------------------


def test_scan_folder_and_api_end_to_end(tmp_path: Path):
    v1 = _make_test_mp4(tmp_path / "01_hook_kinetic.mp4", duration_sec=5.0, with_audio=True)
    v2 = _make_test_mp4(tmp_path / "02_process_flow.mp4", duration_sec=4.0, with_audio=False)
    (tmp_path / "notes.txt").write_text("ignore me", encoding="utf-8")

    scan = scan_broll_folder(str(tmp_path))
    assert scan.total_videos == 2
    assert scan.videos[0].filename == "01_hook_kinetic.mp4"
    assert scan.videos[0].has_audio is True
    assert scan.videos[0].width == 320
    assert scan.videos[0].height == 180
    assert scan.videos[0].duration_sec == pytest.approx(5.0, abs=0.35)
    assert scan.videos[1].has_audio is False

    client = TestClient(_broll_app)

    # 1. Upload .json manifest file (Drop Box flow)
    manifest_bytes = json.dumps(
        [
            {"title": "01_hook_kinetic.mp4", "start": "00:00:01,500", "end": "00:00:04,500", "style": "Kinetic Typography"},
            {"title": "02_process_flow.mp4", "start": "00:00:10,000", "end": "00:00:14,000", "style": "3D and Process Flow"},
        ]
    ).encode("utf-8")
    up_res = client.post(
        "/api/broll/upload-manifest",
        files={"file": ("broll_timeline.json", manifest_bytes, "application/json")},
    )
    assert up_res.status_code == 200
    up_data = up_res.json()
    assert up_data["manifest"]["total_clips"] == 2

    # 2. Scan folder via API
    scan_res = client.post("/api/broll/scan-folder", json={"folder_path": str(tmp_path)})
    assert scan_res.status_code == 200
    scan_data = scan_res.json()
    assert scan_data["total_videos"] == 2

    # 3. Match via API
    match_res = client.post(
        "/api/broll/match",
        json={
            "clips": up_data["manifest"]["clips"],
            "videos": scan_data["videos"],
            "allow_order_fallback": True,
            "trim_to_end": True,
            "prevent_overlap": True,
        },
    )
    assert match_res.status_code == 200
    match_data = match_res.json()
    assert match_data["matched_count"] == 2
    assert match_data["unmatched_count"] == 0

    # 4. Preview local video endpoint
    prev_res = client.get("/api/broll/video-preview", params={"path": str(v1)})
    assert prev_res.status_code == 200
    assert prev_res.headers["content-type"].startswith("video/mp4")

    # 5. Upload videos batch endpoint (drag-and-drop folder flow)
    with v1.open("rb") as f1, v2.open("rb") as f2:
        batch_res = client.post(
            "/api/broll/upload-videos",
            files=[
                ("files", ("01_hook_kinetic.mp4", f1, "video/mp4")),
                ("files", ("02_process_flow.mp4", f2, "video/mp4")),
                ("files", ("readme.txt", b"skip", "text/plain")),
            ],
        )
    assert batch_res.status_code == 200
    batch_data = batch_res.json()
    assert batch_data["source_type"] == "uploaded_batch"
    assert batch_data["total_videos"] == 2
    assert any("Skipped 1 non-video" in w for w in batch_data["warnings"])

    # 6. Apply to Resolve (mocking bridge_manager)
    apply_clips = [
        {
            "id": it["clip"]["id"],
            "title": it["clip"]["title"],
            "file_path": it["video"]["file_path"],
            "start_sec": it["clip"]["start_sec"],
            "target_duration_sec": it["effective_duration_sec"],
            "source_duration_sec": it["video"]["duration_sec"],
            "source_fps": it["video"]["fps"],
            "has_audio": it["video"]["has_audio"],
            "style": it["clip"]["style"],
            "spoken_cue": it["clip"]["spoken_cue"],
        }
        for it in match_data["items"]
    ]
    fake_bridge_result = {
        "timeline_name": "Ep12_SilenceCut",
        "bin_name": "SilenceCut_BRoll",
        "video_track_index": 2,
        "audio_track_index": 5,
        "requested_clips": 2,
        "placed_clips": 2,
        "placed_audio_clips": 1,
        "markers_added": 2,
    }
    with (
        patch("app.api.broll_routes.bridge_manager.is_connected", return_value=True),
        patch(
            "app.api.broll_routes.bridge_manager.execute_command",
            new=AsyncMock(return_value=fake_bridge_result),
        ) as mock_exec,
    ):
        apply_res = client.post(
            "/api/broll/apply",
            json={
                "clips": apply_clips,
                "bin_name": "SilenceCut_BRoll",
                "video_track_index": 2,
                "audio_track_index": 5,
                "audio_mode": "include_sfx",
                "timeline_fps": 24.0,
                "add_markers": True,
                "replace_existing": False,
            },
        )
        assert apply_res.status_code == 200
        apply_data = apply_res.json()
        assert apply_data["dispatched"] is True
        assert apply_data["requested_clips"] == 2
        assert apply_data["bridge_result"]["placed_clips"] == 2
        mock_exec.assert_awaited_once()
        action_name, payload_sent = mock_exec.call_args.args
        assert action_name == "apply_broll"
        assert payload_sent["videoTrackIndex"] == 2
        assert payload_sent["audioTrackIndex"] == 5
        assert payload_sent["includeAudio"] is True
        assert len(payload_sent["clips"]) == 2
        assert payload_sent["clips"][0]["offsetSec"] == 1.5
        assert payload_sent["clips"][0]["targetDurationSec"] == 3.0
