"""TDD unit tests for Facecam Pro adaptive lighting analyzer and CDL solver."""

from __future__ import annotations

import numpy as np
import pytest

from app.core.facecam_analyzer import (
    FACECAM_PRESETS,
    analyze_rgb_frames,
    compute_adaptive_cdl,
    resolve_effective_mode,
)
from app.core.facecam_schemas import FacecamOverrides


def _make_frame(r: float, g: float, b: float, noise_std: float = 0.0, sharp_checker: bool = True) -> np.ndarray:
    """Create a synthetic float32 RGB frame in [0, 1] of shape (120, 160, 3)."""
    rng = np.random.default_rng(42)
    img = np.zeros((120, 160, 3), dtype=np.float32)
    img[..., 0] = r
    img[..., 1] = g
    img[..., 2] = b
    if sharp_checker:
        # Add mild structured detail in the center (simulated face edges)
        img[30:90, 50:110:2, :] += 0.08
    if noise_std > 0.0:
        img += rng.normal(0.0, noise_std, size=img.shape).astype(np.float32)
    return np.clip(img, 0.0, 1.0)


def test_presets_catalog_has_all_four_presets():
    ids = {p.preset_id for p in FACECAM_PRESETS}
    assert ids == {"crisp_studio", "warm_broadcast", "clean_daylight", "lowlight_rescue"}


def test_warm_indoor_lighting_detected_and_wb_corrected():
    # Warm tungsten indoor cast: strong red/green, weak blue
    frames = [_make_frame(0.58, 0.48, 0.34, noise_std=0.004) for _ in range(3)]
    telemetry = analyze_rgb_frames(frames)

    assert telemetry.lighting_class == "warm_indoor"
    assert telemetry.wb_shift_bg < -0.05
    assert telemetry.recommended_mode == "resolve_color_page"

    cdl = compute_adaptive_cdl(telemetry, FacecamOverrides(preset_id="crisp_studio", auto_lighting=True))
    # Blue slope should be boosted relative to red slope to neutralize warm yellow cast
    assert cdl.slope[2] > cdl.slope[0]
    # All CDL values remain within safe skin-tone bounds
    for s in cdl.slope:
        assert 0.80 <= s <= 1.28
    for p in cdl.power:
        assert 0.80 <= p <= 1.20


def test_low_light_noisy_frame_recommends_ffmpeg_mode_and_lifts_exposure():
    # Dim evening shot with high sensor grain
    frames = [_make_frame(0.18, 0.17, 0.16, noise_std=0.045, sharp_checker=False) for _ in range(3)]
    telemetry = analyze_rgb_frames(frames)

    assert telemetry.luma_mean < 0.28
    assert telemetry.noise_floor_est > 0.018
    assert telemetry.lighting_class == "low_light_noisy"
    assert telemetry.recommended_mode == "ffmpeg_lowlight"

    cdl = compute_adaptive_cdl(telemetry, FacecamOverrides(preset_id="lowlight_rescue", auto_lighting=True))
    # Exposure lifted via slope > 1.05 and/or gamma power < 1.0
    assert (sum(cdl.slope) / 3.0) > 1.04
    assert (sum(cdl.power) / 3.0) < 0.98

    assert resolve_effective_mode("auto", telemetry) == "ffmpeg_lowlight"
    assert resolve_effective_mode("resolve_color_page", telemetry) == "resolve_color_page"


def test_overexposed_frame_pulls_down_highlights():
    frames = [_make_frame(0.84, 0.84, 0.84, noise_std=0.003) for _ in range(3)]
    telemetry = analyze_rgb_frames(frames)

    assert telemetry.luma_mean > 0.70
    assert telemetry.lighting_class == "overexposed_flat"

    cdl = compute_adaptive_cdl(telemetry, FacecamOverrides(preset_id="clean_daylight", auto_lighting=True))
    assert (sum(cdl.slope) / 3.0) < 0.98


def test_cdl_to_resolve_dict_formatting():
    frames = [_make_frame(0.46, 0.46, 0.46, noise_std=0.004)]
    telemetry = analyze_rgb_frames(frames)
    cdl = compute_adaptive_cdl(telemetry, FacecamOverrides())
    d = cdl.to_resolve_dict()

    assert set(d.keys()) == {"NodeIndex", "Slope", "Offset", "Power", "Saturation"}
    assert d["NodeIndex"] == "1"
    assert len(d["Slope"].split()) == 3
    assert len(d["Offset"].split()) == 3
    assert len(d["Power"].split()) == 3


def test_empty_frames_raises_value_error():
    with pytest.raises(ValueError):
        analyze_rgb_frames([])
