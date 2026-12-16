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
    """All Fusion transform/background nodes in SilenceCut.lua must avoid blurry Linear filtering and 8-bit crushing."""
    lua_src = LUA_PATH.read_text(encoding="utf-8")

    # Frame & Mask
    fm_start = lua_src.index("local function handle_apply_frame_mask")
    fm_end = lua_src.index("local function handle_remove_frame_mask", fm_start)
    fm_block = lua_src[fm_start:fm_end]
    assert 'clear_bg:SetInput("Depth", 4)' in fm_block
    assert 'border_bg:SetInput("Depth", 4)' in fm_block
    assert 'inner_xf:SetInput("FilterMethod", "Lanczos")' in fm_block
    assert 'cutout:SetInput("FilterMethod", "Lanczos")' in fm_block
    assert 'place_xf:SetInput("FilterMethod", "Lanczos")' in fm_block

    # Dynamic Zoom
    dz_start = lua_src.index("local function handle_apply_dynamic_zoom")
    dz_end = lua_src.index("local function handle_remove_dynamic_zoom", dz_start)
    assert 'xf:SetInput("FilterMethod", "Lanczos")' in lua_src[dz_start:dz_end]

    # Image Anim
    ia_start = lua_src.index("local function handle_apply_image_anim")
    ia_end = lua_src.index("local function handle_remove_image_anim", ia_start)
    ia_block = lua_src[ia_start:ia_end]
    assert 'xf:SetInput("FilterMethod", "Lanczos")' in ia_block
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
