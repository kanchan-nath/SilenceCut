"""TDD unit tests for Facecam Pro 33x33x33 .cube 3D LUT Color Page engine & MCP tool."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.core.facecam_analyzer import analyze_rgb_frames, compute_adaptive_cdl
from app.core.facecam_engine import build_ffmpeg_facecam_filter_chain, render_before_after_preview
from app.core.facecam_lut import (
    apply_pro_color_grade_rgb,
    compute_adaptive_color_grade,
    generate_cube_lut_text,
    write_cube_lut,
)
from app.core.facecam_schemas import (
    ColorWheelValues,
    FacecamOverrides,
    HslAdjustments,
    HslBandAdjustment,
    ProColorGrade,
)
from app.mcp_server import SilenceCutMCPServer


def test_identity_grade_preserves_rgb_values():
    grade = ProColorGrade(highlight_rolloff=0.0)
    rgb = np.array(
        [
            [0.0, 0.0, 0.0],
            [0.5, 0.5, 0.5],
            [0.8, 0.4, 0.2],
            [0.2, 0.7, 0.9],
            [1.0, 1.0, 1.0],
        ],
        dtype=np.float32,
    )
    out = apply_pro_color_grade_rgb(rgb, grade)
    np.testing.assert_allclose(out, rgb, atol=1e-4)


def test_cube_lut_format_and_r_fastest_ordering(tmp_path: Path):
    grade = ProColorGrade(
        exposure_ev=0.15,
        temperature=0.1,
        lift=ColorWheelValues(b=0.05),
        gamma=ColorWheelValues(r=0.04, master=0.02),
        gain=ColorWheelValues(r=0.05, b=-0.04),
        contrast=1.1,
        vibrance=0.15,
        highlight_rolloff=0.35,
    )
    lut_path = tmp_path / "test_grade.cube"
    write_cube_lut(grade, lut_path, lut_size=17, title="Unit Test Grade")

    lines = lut_path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == 'TITLE "Unit Test Grade"'
    assert lines[1] == "LUT_3D_SIZE 17"
    assert lines[2] == "DOMAIN_MIN 0.0 0.0 0.0"
    assert lines[3] == "DOMAIN_MAX 1.0 1.0 1.0"
    data_lines = lines[4:]
    assert len(data_lines) == 17 ** 3

    # Verify R-fastest ordering: index 0 is (0,0,0), index 1 has higher R than G/B
    r0, g0, b0 = [float(x) for x in data_lines[0].split()]
    r1, g1, b1 = [float(x) for x in data_lines[1].split()]
    assert r1 > r0
    assert (r1 - r0) > abs(g1 - g0)
    assert (r1 - r0) > abs(b1 - b0)


def test_skin_protection_limits_skin_saturation_boost_vs_background():
    # Skin-like warm peach pixel vs saturated blue background pixel
    skin_rgb = np.array([[0.72, 0.52, 0.38]], dtype=np.float32)
    blue_rgb = np.array([[0.22, 0.38, 0.65]], dtype=np.float32)

    grade_protected = ProColorGrade(saturation=1.45, vibrance=0.3, skin_protect=1.0, highlight_rolloff=0.0)
    grade_unprotected = ProColorGrade(saturation=1.45, vibrance=0.3, skin_protect=0.0, highlight_rolloff=0.0)

    skin_prot = apply_pro_color_grade_rgb(skin_rgb, grade_protected)[0]
    skin_unprot = apply_pro_color_grade_rgb(skin_rgb, grade_unprotected)[0]
    blue_prot = apply_pro_color_grade_rgb(blue_rgb, grade_protected)[0]
    blue_unprot = apply_pro_color_grade_rgb(blue_rgb, grade_unprotected)[0]

    # Protected skin should have less chroma spread (R - B) than unprotected skin
    assert (skin_prot[0] - skin_prot[2]) < (skin_unprot[0] - skin_unprot[2]) - 0.02
    # Blue background should be unaffected by skin protection
    np.testing.assert_allclose(blue_prot, blue_unprot, atol=1e-4)


def test_hsl_blue_band_shifts_blue_without_touching_skin():
    skin_rgb = np.array([[0.72, 0.52, 0.38]], dtype=np.float32)
    blue_rgb = np.array([[0.15, 0.30, 0.78]], dtype=np.float32)

    grade = ProColorGrade(
        highlight_rolloff=0.0,
        hsl=HslAdjustments(blue=HslBandAdjustment(hue=-15.0, sat=0.35, lum=-0.12)),
    )
    skin_out = apply_pro_color_grade_rgb(skin_rgb, grade)
    blue_out = apply_pro_color_grade_rgb(blue_rgb, grade)

    np.testing.assert_allclose(skin_out, skin_rgb, atol=1e-3)
    assert np.linalg.norm(blue_out - blue_rgb) > 0.05


def test_adaptive_grade_detects_skin_and_layers_user_pro_color():
    # Synthetic frame with warm skin patch in center
    frame = np.full((120, 160, 3), 0.32, dtype=np.float32)
    frame[25:95, 45:115] = [0.68, 0.49, 0.36]
    telemetry = analyze_rgb_frames([frame])

    assert telemetry.skin_pixel_ratio > 0.15
    assert 10.0 <= telemetry.skin_hue_deg <= 45.0

    user_pro = ProColorGrade(
        exposure_ev=0.2,
        lift=ColorWheelValues(b=0.06, master=-0.02),
        highlights=-0.25,
    )
    overrides = FacecamOverrides(preset_id="crisp_studio", pro_color=user_pro)
    grade = compute_adaptive_color_grade(telemetry, overrides)

    assert grade.lift.b > 0.06
    assert grade.highlights < -0.15


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_ffmpeg_lut3d_preview_renders_cleanly(tmp_path: Path):
    src_mp4 = tmp_path / "facecam_lut_test.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=0.8:size=320x240:rate=24",
            "-pix_fmt",
            "yuv420p",
            str(src_mp4),
        ],
        check=True,
    )

    frame = np.full((120, 160, 3), 0.45, dtype=np.float32)
    telemetry = analyze_rgb_frames([frame])
    overrides = FacecamOverrides(preset_id="warm_broadcast", use_3d_lut=True)
    cdl = compute_adaptive_cdl(telemetry, overrides)
    pro_grade = compute_adaptive_color_grade(telemetry, overrides)
    lut_path = write_cube_lut(pro_grade, tmp_path / "grade.cube", lut_size=33)

    chain = build_ffmpeg_facecam_filter_chain(
        telemetry, cdl, overrides, include_denoise=False, lut_path=lut_path
    )
    assert "lut3d=file=" in chain
    assert "eq=brightness=" not in chain

    raw_jpg, enh_jpg = render_before_after_preview(
        src_mp4,
        sample_sec=0.3,
        raw_out=tmp_path / "raw.jpg",
        enhanced_out=tmp_path / "enh.jpg",
        filter_chain=chain,
    )
    assert raw_jpg.is_file() and raw_jpg.stat().st_size > 1000
    assert enh_jpg.is_file() and enh_jpg.stat().st_size > 1000


def test_mcp_grade_facecam_analyze_and_apply_routing():
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    class FakeClient:
        def get(self, path: str, timeout_sec: float | None = None) -> Any:
            calls.append(("GET", path, None))
            return {}

        def post(self, path: str, payload: dict[str, Any] | None = None, timeout_sec: float | None = None) -> Any:
            calls.append(("POST", path, payload))
            return {"ok": True, "path": path, "applied_clips": 3, "lut_applied_clips": 3}

    server = SilenceCutMCPServer(client=FakeClient())  # type: ignore[arg-type]

    # Dry-run analyze
    resp_analyze = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "silencecut_grade_facecam",
                "arguments": {"apply": False, "track_index": 2, "preset_id": "warm_broadcast"},
            },
        }
    )
    assert resp_analyze is not None and not resp_analyze["result"]["isError"]
    assert calls[-1][1] == "/api/facecam/analyze"
    assert calls[-1][2]["track_index"] == 2
    assert calls[-1][2]["overrides"]["preset_id"] == "warm_broadcast"

    # Full apply with per_clip_auto + pro_color
    resp_apply = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "silencecut_grade_facecam",
                "arguments": {
                    "apply": True,
                    "per_clip_auto": True,
                    "pro_color": {"exposure_ev": 0.25, "vibrance": 0.2},
                },
            },
        }
    )
    assert resp_apply is not None and not resp_apply["result"]["isError"]
    assert calls[-1][1] == "/api/facecam/apply"
    assert calls[-1][2]["overrides"]["per_clip_auto"] is True
    assert calls[-1][2]["overrides"]["pro_color"]["exposure_ev"] == 0.25
