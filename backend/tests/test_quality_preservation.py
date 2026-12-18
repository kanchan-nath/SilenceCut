"""Quality preservation audit tests across ALL SilenceCut features (Bug 2)."""

from __future__ import annotations

from pathlib import Path

from app.core.transitions_schemas import OverlayTransitionSettings

REPO_ROOT = Path(__file__).resolve().parents[2]
LUA_PATH = REPO_ROOT / "resolve" / "scripts" / "SilenceCut.lua"
FACECAM_ENGINE_PATH = REPO_ROOT / "backend" / "app" / "core" / "facecam_engine.py"
MOTION_RENDERER_PATH = REPO_ROOT / "backend" / "app" / "core" / "motion_renderer.py"


def test_transitions_default_resolution_is_1080p() -> None:
    """Transitions overlay default must be full 1080p (not 720p)."""
    settings = OverlayTransitionSettings()
    assert settings.resolution == "1080p"


def test_lua_frame_mask_dynamic_zoom_and_image_anim_use_high_quality_filtering_and_depth() -> None:
    """All Fusion transform/background nodes in SilenceCut.lua must use numeric Lanczos (8), never string 'Lanczos'."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")

    # Regression guard: DaVinci Resolve Fusion FilterMethod is a 0-indexed integer ComboControl (2=Linear, 8=Lanczos).
    # Passing string "Lanczos" fails silently inside pcall and leaves nodes on blurry Linear (2).
    assert 'SetInput("FilterMethod", "Lanczos")' not in lua_src
    assert "local FUSION_FILTER_LANCZOS = 8" in lua_src
    assert "local function _set_lanczos_filter(tool)" in lua_src
    assert 'tool:SetInput("FilterMethod", FUSION_FILTER_LANCZOS)' in lua_src

    # Frame & Mask
    fm_start = lua_src.index("local function handle_apply_frame_mask")
    fm_end = lua_src.index("local function handle_remove_frame_mask", fm_start)
    fm_block = lua_src[fm_start:fm_end]
    assert 'clear_bg:SetInput("Depth", 4)' in fm_block
    assert 'border_bg:SetInput("Depth", 4)' in fm_block
    assert "_set_lanczos_filter(inner_xf)" in fm_block
    assert "_set_lanczos_filter(cutout)" in fm_block
    assert "_set_lanczos_filter(b_merge)" in fm_block
    assert "_set_lanczos_filter(place_xf)" in fm_block
    # Even-parity source crop alignment prevents 0.5px subpixel blur when centering on 1920x1080
    assert "crop_w % 2 ~= tl_width % 2" in fm_block
    assert "crop_h % 2 ~= tl_height % 2" in fm_block
    # Single-pass static placement folds outer_scale into cutout so PlaceXF stays identity (no double resampling)
    assert "local is_static_placement =" in fm_block
    assert "fit_merge_scale * outer_scale" in fm_block

    # Dynamic Zoom
    dz_start = lua_src.index("local function handle_apply_dynamic_zoom")
    dz_end = lua_src.index("local function handle_remove_dynamic_zoom", dz_start)
    assert "_set_lanczos_filter(xf)" in lua_src[dz_start:dz_end]

    # Image Anim
    ia_start = lua_src.index("local function handle_apply_image_anim")
    ia_end = lua_src.index("local function handle_remove_image_anim", ia_start)
    ia_block = lua_src[ia_start:ia_end]
    assert "_set_lanczos_filter(cmerge)" in ia_block
    assert "_set_lanczos_filter(xf)" in ia_block
    assert 'cbg:SetInput("Depth", 4)' in ia_block


def test_facecam_mode_b_uses_visually_lossless_prores_422_hq_primary() -> None:
    """Facecam Pro Mode B must encode ProRes 422 HQ 10-bit 4:2:2 primary with high-bitrate fallbacks."""
    src = FACECAM_ENGINE_PATH.read_text(encoding="utf-8")
    assert "prores_ks" in src
    assert "yuv422p10le" in src
    assert '"45M"' in src
    assert '"14"' in src


def test_motion_renderer_uses_visually_lossless_crf14_and_lanczos() -> None:
    """Motion graphics renderer must encode at CRF 14 (visually lossless) with Lanczos scaling."""
    src = MOTION_RENDERER_PATH.read_text(encoding="utf-8")
    assert '"-crf", "14"' in src
    assert "flags=lanczos" in src
