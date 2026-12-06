"""TDD unit tests for Facecam Pro FFmpeg filter chain and preview renderer."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.core.facecam_analyzer import analyze_rgb_frames, compute_adaptive_cdl
from app.core.facecam_engine import (
    build_ffmpeg_facecam_filter_chain,
    render_before_after_preview,
    render_mode_b_videotoolbox_clip,
)
from app.core.facecam_schemas import FacecamOverrides
import numpy as np


def _sample_telemetry_and_cdl(noisy: bool = False):
    rng = np.random.default_rng(7)
    base = np.full((120, 160, 3), 0.35 if noisy else 0.48, dtype=np.float32)
    base[..., 0] += 0.08  # slight warm cast
    if noisy:
        base += rng.normal(0.0, 0.04, size=base.shape).astype(np.float32)
    frame = np.clip(base, 0.0, 1.0)
    telemetry = analyze_rgb_frames([frame])
    overrides = FacecamOverrides(preset_id="crisp_studio", denoise=0.45, sharpness=0.5, vignette=0.25)
    cdl = compute_adaptive_cdl(telemetry, overrides)
    return telemetry, cdl, overrides


def test_filter_chain_includes_denoise_eq_cas_vignette():
    telemetry, cdl, overrides = _sample_telemetry_and_cdl(noisy=True)
    chain = build_ffmpeg_facecam_filter_chain(telemetry, cdl, overrides, include_denoise=True)

    assert "hqdn3d=" in chain
    assert "eq=brightness=" in chain
    assert "cas=strength=" in chain
    assert "vignette=angle=" in chain
    # Denoise must come BEFORE sharpening so grain is not amplified
    assert chain.index("hqdn3d=") < chain.index("cas=")


def test_filter_chain_omits_denoise_when_disabled():
    telemetry, cdl, overrides = _sample_telemetry_and_cdl(noisy=False)
    chain = build_ffmpeg_facecam_filter_chain(telemetry, cdl, overrides, include_denoise=False)

    assert "hqdn3d=" not in chain
    assert "eq=brightness=" in chain
    assert "cas=strength=" in chain


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_before_after_preview_and_mode_b_render(tmp_path: Path):
    # Generate a 1-second synthetic test video
    src_mp4 = tmp_path / "synthetic_facecam.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1.0:size=320x240:rate=24",
            "-pix_fmt",
            "yuv420p",
            str(src_mp4),
        ],
        check=True,
    )

    telemetry, cdl, overrides = _sample_telemetry_and_cdl(noisy=True)
    chain = build_ffmpeg_facecam_filter_chain(telemetry, cdl, overrides, include_denoise=True)

    raw_jpg, enh_jpg = render_before_after_preview(
        src_mp4,
        sample_sec=0.4,
        raw_out=tmp_path / "raw.jpg",
        enhanced_out=tmp_path / "enh.jpg",
        filter_chain=chain,
    )
    assert raw_jpg.is_file() and raw_jpg.stat().st_size > 1000
    assert enh_jpg.is_file() and enh_jpg.stat().st_size > 1000

    out_mov = render_mode_b_videotoolbox_clip(
        src_mp4,
        start_sec=0.1,
        duration_sec=0.6,
        output_path=tmp_path / "polished.mov",
        filter_chain=chain,
    )
    assert out_mov.is_file() and out_mov.stat().st_size > 2000
