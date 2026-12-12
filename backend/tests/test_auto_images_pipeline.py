"""Comprehensive tests for Step 19: Auto Images + Green Screen Removal (Option C)."""

from __future__ import annotations

import json
import shutil
import subprocess
import zlib
import struct
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.auto_images_engine import (
    match_auto_images,
    normalize_chroma_hex,
    parse_auto_images_manifest,
    parse_hex_rgb,
    prekey_image_to_transparent_png,
    probe_image_asset,
    read_image_dimensions,
    scan_auto_images_folder,
)
from app.main import app


def _make_solid_png(path: Path, width: int, height: int, rgb: tuple[int, int, int], center_rgb: tuple[int, int, int] | None = None) -> Path:
    """Write a minimal uncompressed-filter RGB PNG file in pure Python (zero Pillow dependency)."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # filter type 0
        for x in range(width):
            in_center = (
                center_rgb is not None
                and width // 4 <= x < (3 * width) // 4
                and height // 4 <= y < (3 * height) // 4
            )
            r, g, b = center_rgb if in_center else rgb
            raw_rows.extend((r, g, b))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw_rows)))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png_bytes)
    return path


SAMPLE_USER_MANIFEST = {
    "project_format": "1:1_greenscreen_overlay",
    "chroma_key_hex": "#00B140",
    "clips": [
        {
            "id": 1,
            "title": "01_00m00s_20_dollars_text",
            "filename": "01_00m00s_20_dollars_text.png",
            "start_srt": "00:00:00,990",
            "end_srt": "00:00:02,490",
            "start_seconds": 0.99,
            "end_seconds": 2.49,
            "duration_seconds": 1.5,
            "mode": "TEXT",
            "style": "green-screen",
            "anim_preset": "cash_ping",
            "spoken_cue": "$20 on",
            "prompt": "Centered bold 3D kinetic typography reading $20",
        },
        {
            "id": 2,
            "title": "02_00m05s_antigravity_hero",
            "filename": "02_00m05s_antigravity_hero.png",
            "start_srt": "00:00:05,618",
            "end_srt": "00:00:07,618",
            "start_seconds": 5.618,
            "end_seconds": 7.618,
            "duration_seconds": 2.0,
            "mode": "HERO_LOGO",
            "style": "green-screen",
            "anim_preset": "elastic_whip",
            "spoken_cue": "and Antigravity can",
        },
        {
            "id": 3,
            "title": "03_00m07s_claude_code_logo",
            "filename": "03_00m07s_claude_code_logo.png",
            "start_srt": "00:00:07,817",
            "end_srt": "00:00:09,817",
            "start_seconds": 7.817,
            "end_seconds": 9.817,
            "duration_seconds": 2.0,
            "mode": "LOGO",
            "style": "green-screen",
            "anim_preset": "icon_tilt_pop",
            "spoken_cue": "see that Claude Code approach just",
        },
    ],
}


def test_parse_exact_user_manifest():
    res = parse_auto_images_manifest(json.dumps(SAMPLE_USER_MANIFEST))
    assert res.detected_format == "greenscreen_overlay_clips"
    assert res.project_format == "1:1_greenscreen_overlay"
    assert res.chroma_key_hex == "#00B140"
    assert res.total_clips == 3
    assert res.clips[0].filename == "01_00m00s_20_dollars_text.png"
    assert res.clips[0].start_sec == pytest.approx(0.99)
    assert res.clips[0].end_sec == pytest.approx(2.49)
    assert res.clips[0].duration_sec == pytest.approx(1.5)
    assert res.clips[0].mode == "TEXT"
    assert res.clips[0].anim_preset == "cash_ping"
    assert res.clips[1].spoken_cue == "and Antigravity can"


def test_parse_markdown_fenced_and_hex_helpers():
    fenced = f"```json\n{json.dumps(SAMPLE_USER_MANIFEST)}\n```"
    res = parse_auto_images_manifest(fenced)
    assert res.total_clips == 3
    assert normalize_chroma_hex("00b140") == "#00B140"
    assert normalize_chroma_hex("invalid") == "#00B140"
    r, g, b = parse_hex_rgb("#00B140")
    assert r == 0.0
    assert 0.69 < g < 0.70
    assert 0.25 < b < 0.26


def test_cap_5s_and_clamp_overlaps(tmp_path: Path):
    p1 = _make_solid_png(tmp_path / "01_long.png", 64, 64, (0, 177, 64))
    p2 = _make_solid_png(tmp_path / "02_overlap.png", 64, 64, (0, 177, 64))

    manifest = parse_auto_images_manifest(
        json.dumps(
            {
                "clips": [
                    {
                        "id": 1,
                        "filename": "01_long.png",
                        "start_seconds": 1.0,
                        "end_seconds": 9.0,  # 8.0s -> capped to 5.0s, then clamped to 2.5s by clip 2
                    },
                    {
                        "id": 2,
                        "filename": "02_overlap.png",
                        "start_seconds": 3.5,
                        "end_seconds": 12.0,  # 8.5s -> capped at 5.0s
                    },
                ]
            }
        )
    )
    scan = scan_auto_images_folder(str(tmp_path))
    matched = match_auto_images(manifest.clips, scan.images, prevent_overlap=True)

    assert matched.matched_count == 2
    assert matched.items[0].capped_at_max is True
    assert matched.items[0].clamped_for_overlap is True
    assert matched.items[0].effective_duration_sec == pytest.approx(2.5)
    assert matched.items[1].capped_at_max is True
    assert matched.items[1].clamped_for_overlap is False
    assert matched.items[1].effective_duration_sec == pytest.approx(5.0)
    assert read_image_dimensions(p1) == (64, 64)
    assert probe_image_asset(p2).width == 64


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") or Path("/opt/homebrew/bin/ffmpeg").exists()),
    reason="FFmpeg not installed",
)
def test_prekey_image_to_transparent_png_removes_green_screen(tmp_path: Path):
    src = _make_solid_png(
        tmp_path / "01_20_dollars.png",
        64,
        64,
        rgb=(0, 177, 64),  # #00B140 green background
        center_rgb=(220, 30, 30),  # red subject in center
    )
    out_dir = tmp_path / "prekeyed"
    keyed_1 = prekey_image_to_transparent_png(src, out_dir, chroma_key_hex="#00B140")
    assert keyed_1.is_file()
    assert read_image_dimensions(keyed_1) == (64, 64)

    # Verify cache hit returns the exact same file path
    keyed_2 = prekey_image_to_transparent_png(src, out_dir, chroma_key_hex="#00B140")
    assert keyed_1 == keyed_2

    # Decode raw RGBA via ffmpeg to verify corner is transparent (A==0) and center is opaque (A>200)
    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(keyed_1),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
    )
    raw = proc.stdout
    assert len(raw) == 64 * 64 * 4
    corner_alpha = raw[3]
    center_offset = (32 * 64 + 32) * 4
    center_alpha = raw[center_offset + 3]
    assert corner_alpha == 0
    assert center_alpha >= 200


def test_auto_images_routes_all_three_green_screen_modes(tmp_path: Path):
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    p1 = _make_solid_png(img_dir / "01_00m00s_20_dollars_text.png", 64, 64, (0, 177, 64), (220, 30, 30))
    client = TestClient(app)

    # 1. Parse
    r_parse = client.post("/api/auto-images/parse-manifest", json={"raw_json": json.dumps(SAMPLE_USER_MANIFEST)})
    assert r_parse.status_code == 200
    assert r_parse.json()["chroma_key_hex"] == "#00B140"

    # 2. Scan
    r_scan = client.post("/api/auto-images/scan-folder", json={"folder_path": str(img_dir)})
    assert r_scan.status_code == 200
    assert r_scan.json()["total_images"] == 1

    # 3. Match
    r_match = client.post(
        "/api/auto-images/match",
        json={
            "clips": r_parse.json()["clips"],
            "images": r_scan.json()["images"],
            "prevent_overlap": True,
        },
    )
    assert r_match.status_code == 200
    assert r_match.json()["matched_count"] == 1
    assert r_match.json()["unmatched_count"] == 2

    # 4. Apply across all 3 Option C modes with mocked Resolve bridge
    base_apply = {
        "clips": [
            {
                "id": 1,
                "title": "01_00m00s_20_dollars_text",
                "file_path": str(p1),
                "start_sec": 0.99,
                "duration_sec": 1.5,
                "mode": "TEXT",
                "style": "green-screen",
                "anim_preset": "cash_ping",
                "spoken_cue": "$20 on",
            }
        ],
        "video_track_index": 5,
        "timeline_fps": 24.0,
        "chroma_key_hex": "#00B140",
    }

    with (
        patch("app.api.auto_images_routes.bridge_manager.is_connected", return_value=True),
        patch(
            "app.api.auto_images_routes.bridge_manager.execute_command",
            new_callable=AsyncMock,
            return_value={"placed_clips": 1, "video_track_index": 5, "timeline_name": "Timeline 1"},
        ) as mock_exec,
        patch("app.api.auto_images_routes.get_project_media_dir", return_value=tmp_path / "media_cache"),
    ):
        # Mode A: prekey_png
        r_a = client.post("/api/auto-images/apply", json={**base_apply, "green_screen_mode": "prekey_png"})
        assert r_a.status_code == 200
        body_a = r_a.json()
        assert body_a["green_screen_mode"] == "prekey_png"
        assert body_a["prekeyed_count"] == 1
        assert body_a["resolve_payload"]["applyDeltaKeyer"] is False
        assert "_keyed_" in body_a["resolve_payload"]["clips"][0]["filePath"]

        # Mode B: resolve_deltakeyer
        r_b = client.post("/api/auto-images/apply", json={**base_apply, "green_screen_mode": "resolve_deltakeyer"})
        assert r_b.status_code == 200
        body_b = r_b.json()
        assert body_b["green_screen_mode"] == "resolve_deltakeyer"
        assert body_b["prekeyed_count"] == 0
        assert body_b["resolve_payload"]["applyDeltaKeyer"] is True
        assert body_b["resolve_payload"]["chromaKeyRgb"][1] > 0.69
        assert body_b["resolve_payload"]["baseCompPath"].endswith(".comp")

        # Mode C: off
        r_c = client.post("/api/auto-images/apply", json={**base_apply, "green_screen_mode": "off"})
        assert r_c.status_code == 200
        body_c = r_c.json()
        assert body_c["prekeyed_count"] == 0
        assert body_c["resolve_payload"]["applyDeltaKeyer"] is False
        assert body_c["resolve_payload"]["clips"][0]["filePath"] == str(p1.resolve())
        assert mock_exec.call_count == 3


def test_lua_bridge_auto_images_contract():
    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    src = lua_path.read_text(encoding="utf-8")
    assert "local function handle_apply_auto_images(payload)" in src
    assert "apply_auto_images = true," in src
    assert 'elseif action == "apply_auto_images" then' in src
    assert "math.min(5.0," in src
    assert 'tl:SetTrackEnable("video", v_track_idx, true)' in src
    assert 'comp:AddTool("DeltaKeyer"' in src
