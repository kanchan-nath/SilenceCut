"""Unit tests for the SilenceCut Frame & Mask Studio engine and FastAPI routes."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.frame_mask_engine import (
    FRAME_MASK_PRESETS,
    compute_fusion_mask_payload,
    ensure_base_fusion_comp,
    hex_to_rgb_floats,
)
from app.core.frame_mask_schemas import FrameMaskParams
from app.main import app

client = TestClient(app)


def test_presets_endpoint_includes_circle_and_macos13() -> None:
    res = client.get("/api/frame-mask/presets")
    assert res.status_code == 200
    presets = res.json()
    ids = {p["id"] for p in presets}
    assert len(presets) == len(FRAME_MASK_PRESETS) == 8
    assert "obs_macos_screen" in ids
    assert "obs_facecam" in ids
    assert "circular_facecam" in ids
    assert "macos_13_screen" in ids
    assert "macos_full_bleed" in ids
    assert "elliptical_facecam" in ids
    assert "rounded_square_pip" in ids
    assert "vertical_pill_cam" in ids


def test_hex_to_rgb_floats() -> None:
    assert hex_to_rgb_floats("#FFFFFF") == (1.0, 1.0, 1.0)
    assert hex_to_rgb_floats("#000000") == (0.0, 0.0, 0.0)
    r, g, b = hex_to_rgb_floats("#F59E0B")
    assert r == pytest.approx(245 / 255, abs=1e-3)
    assert g == pytest.approx(158 / 255, abs=1e-3)
    assert b == pytest.approx(11 / 255, abs=1e-3)
    # 3-digit shorthand
    assert hex_to_rgb_floats("#f00") == (1.0, 0.0, 0.0)


def test_fusion_payload_circle_16x9_aspect_correction() -> None:
    params = FrameMaskParams(
        shape_type="circle",
        mask_width=0.80,
        mask_height=0.80,
        lock_square=True,
        inner_pan_x=0.12,
        inner_pan_y=-0.08,
        inner_zoom=1.25,
        pos_x=0.84,
        pos_y=0.76,
        outer_scale=0.34,
        border_enabled=True,
        border_color="#FFFFFF",
        border_width_px=6.0,
        shadow_enabled=True,
        shadow_opacity=0.45,
        shadow_offset_y=0.015,
        animation_enabled=True,
        animation_style="pop_scale",
        pop_in_sec=0.35,
        pop_out_sec=0.30,
    )
    payload = compute_fusion_mask_payload(params, timeline_width=1920, timeline_height=1080)

    assert payload["fusionMaskTool"] == "EllipseMask"
    # In Fusion EllipseMask, Width & Height share uniform image-width units (Width == Height == circle)
    assert payload["maskWidth"] == pytest.approx(0.80 / (1920 / 1080), abs=1e-4)
    assert payload["maskHeight"] == pytest.approx(payload["maskWidth"], abs=1e-5)
    assert payload["maskWidth"] * 1920 == pytest.approx(0.80 * 1080, abs=1.0)
    # Inner face displacement: Fusion Y is inverted relative to UI Y
    assert payload["innerCenterX"] == pytest.approx(0.62, abs=1e-4)
    assert payload["innerCenterY"] == pytest.approx(0.58, abs=1e-4)
    assert payload["innerZoom"] == pytest.approx(1.25, abs=1e-4)
    # Outer screen placement: UI (0=top) -> Fusion (0=bottom)
    assert payload["placeCenterX"] == pytest.approx(0.84, abs=1e-4)
    assert payload["placeCenterY"] == pytest.approx(0.24, abs=1e-4)
    assert payload["outerScale"] == pytest.approx(0.34, abs=1e-4)
    # Border & shadow (Fusion Shadow.ShadowOffset is centered at {0.5, 0.5})
    assert payload["borderEnabled"] is True
    assert payload["borderWidth"] == pytest.approx(6.0 / 1920.0, abs=1e-5)
    assert payload["borderRGB"] == [1.0, 1.0, 1.0]
    assert payload["shadowEnabled"] is True
    assert payload["shadowOffsetX"] == pytest.approx(0.5, abs=1e-4)
    assert payload["shadowOffsetY"] == pytest.approx(0.485, abs=1e-4)
    assert payload["animationEnabled"] is True


def test_fusion_payload_circle_9x16_vertical() -> None:
    """Regression test: 9:16 vertical EllipseMask circle must use Width == Height (no double-squashing)."""
    params = FrameMaskParams(shape_type="circle", mask_width=0.70, mask_height=0.70)
    payload = compute_fusion_mask_payload(params, timeline_width=1080, timeline_height=1920)
    assert payload["fusionMaskTool"] == "EllipseMask"
    assert payload["maskWidth"] == pytest.approx(0.70, abs=1e-4)
    assert payload["maskHeight"] == pytest.approx(0.70, abs=1e-4)
    assert payload["shadowOffsetX"] == pytest.approx(0.5, abs=1e-4)
    assert payload["shadowOffsetY"] == pytest.approx(0.485, abs=1e-4)


def test_fusion_payload_rounded_square_and_ellipse_aspect_ratios() -> None:
    """RectangleMask square uses aspect-ratio scaling; EllipseMask ellipse preserves W:H ratio directly."""
    sq_params = FrameMaskParams(
        shape_type="rounded_rect",
        mask_width=0.78,
        mask_height=0.78,
        lock_square=True,
        corner_radius_pct=26.0,
    )
    sq_16x9 = compute_fusion_mask_payload(sq_params, timeline_width=1920, timeline_height=1080)
    assert sq_16x9["fusionMaskTool"] == "RectangleMask"
    assert sq_16x9["maskWidth"] * 1920 == pytest.approx(sq_16x9["maskHeight"] * 1080, abs=1.0)

    sq_9x16 = compute_fusion_mask_payload(sq_params, timeline_width=1080, timeline_height=1920)
    assert sq_9x16["fusionMaskTool"] == "RectangleMask"
    assert sq_9x16["maskWidth"] * 1080 == pytest.approx(sq_9x16["maskHeight"] * 1920, abs=1.0)

    ell_params = FrameMaskParams(
        shape_type="ellipse",
        mask_width=0.62,
        mask_height=0.84,
        lock_square=False,
    )
    ell_9x16 = compute_fusion_mask_payload(ell_params, timeline_width=1080, timeline_height=1920)
    assert ell_9x16["fusionMaskTool"] == "EllipseMask"
    assert ell_9x16["maskWidth"] == pytest.approx(0.62, abs=1e-4)
    assert ell_9x16["maskHeight"] == pytest.approx(0.84, abs=1e-4)

    ell_16x9 = compute_fusion_mask_payload(ell_params, timeline_width=1920, timeline_height=1080)
    assert ell_16x9["maskWidth"] / ell_16x9["maskHeight"] == pytest.approx(0.62 / 0.84, abs=1e-4)


def test_fusion_payload_macos_13_screen_corner_radius() -> None:
    """MacBook Air 13.6" (2560x1664) preset auto-fits both 16:9 and 9:16 timelines with clean rounded corners."""
    macos_preset = next(p for p in FRAME_MASK_PRESETS if p.id == "macos_13_screen")
    mac_aspect = 2560.0 / 1664.0

    # On 16:9 (1920x1080): height=1.0, width=(2560/1664)/(1920/1080)=0.86538
    p_16x9 = compute_fusion_mask_payload(macos_preset.params, timeline_width=1920, timeline_height=1080)
    assert p_16x9["fusionMaskTool"] == "RectangleMask"
    assert p_16x9["fitToSourceAspect"] is True
    assert p_16x9["maskWidth"] == pytest.approx(mac_aspect / (1920.0 / 1080.0), abs=1e-4)
    assert p_16x9["maskHeight"] == pytest.approx(1.0, abs=1e-4)
    assert p_16x9["cornerRadius"] == pytest.approx(0.055, abs=1e-4)
    assert p_16x9["outerScale"] == pytest.approx(0.84, abs=1e-4)
    assert p_16x9["borderEnabled"] is False
    assert p_16x9["shadowEnabled"] is True

    # On 9:16 (1080x1920): width=1.0, height=(1080/1920)/(2560/1664)=0.36562
    p_9x16 = compute_fusion_mask_payload(macos_preset.params, timeline_width=1080, timeline_height=1920)
    assert p_9x16["fusionMaskTool"] == "RectangleMask"
    assert p_9x16["maskWidth"] == pytest.approx(1.0, abs=1e-4)
    assert p_9x16["maskHeight"] == pytest.approx((1080.0 / 1920.0) / mac_aspect, abs=1e-4)
    assert p_9x16["cornerRadius"] == pytest.approx(0.055, abs=1e-4)


def test_context_endpoint_when_disconnected() -> None:
    with patch("app.api.frame_mask_routes.bridge_manager") as mock_bm:
        mock_bm.is_connected.return_value = False
        res = client.get("/api/frame-mask/context?track_index=2&bg_track_index=1")
    assert res.status_code == 200
    body = res.json()
    assert body["connected"] is False
    assert body["clips"] == []


def test_apply_and_remove_require_bridge_connection() -> None:
    with patch("app.api.frame_mask_routes.bridge_manager") as mock_bm:
        mock_bm.is_connected.return_value = False
        res_apply = client.post(
            "/api/frame-mask/apply",
            json={"track_index": 2, "scope": "marked_range", "params": {}},
        )
        res_remove = client.post(
            "/api/frame-mask/remove",
            json={"track_index": 2},
        )
    assert res_apply.status_code == 503
    assert res_remove.status_code == 503


def test_apply_and_remove_succeed_with_mocked_bridge() -> None:
    with patch("app.api.frame_mask_routes.bridge_manager") as mock_bm:
        mock_bm.is_connected.return_value = True
        mock_bm.status.return_value = {"timeline_fps": 24.0}
        mock_bm.execute_command = AsyncMock(
            return_value={
                "status": "ok",
                "timeline_name": "Tutorial_Main",
                "track_index": 2,
                "applied_clips": 2,
                "skipped_clips": 0,
                "scoped_to_mark_in_out": True,
                "message": "Applied Frame & Mask to 2 clip(s) on V2.",
            }
        )
        res = client.post(
            "/api/frame-mask/apply",
            json={
                "track_index": 2,
                "scope": "marked_range",
                "use_mark_in_out": True,
                "mark_in_sec": 10.0,
                "mark_out_sec": 45.0,
                "params": {"shape_type": "circle", "inner_pan_x": 0.1},
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["applied_clips"] == 2
        assert data["skipped_clips"] == 0
        assert data["scoped_to_mark_in_out"] is True

        # Verify Lua action name & flattened Fusion payload structure
        call_args = mock_bm.execute_command.call_args
        assert call_args.args[0] == "apply_frame_mask"
        sent_payload = call_args.args[1]
        assert sent_payload["trackIndex"] == 2
        assert sent_payload["fusionMaskTool"] == "EllipseMask"
        assert sent_payload["innerCenterX"] == pytest.approx(0.6, abs=1e-4)
        assert sent_payload["baseCompPath"].endswith("silencecut_base.comp")
        assert sent_payload["exportCompPath"].endswith("silencecut_export_tmp.comp")

        mock_bm.execute_command = AsyncMock(
            return_value={
                "status": "ok",
                "track_index": 2,
                "removed_clips": 2,
                "message": "Removed Frame & Mask from 2 clip(s) on V2.",
            }
        )
        res_rm = client.post("/api/frame-mask/remove", json={"track_index": 2})
        assert res_rm.status_code == 200
        assert res_rm.json()["removed_clips"] == 2


def test_preview_compound_clip_in_marked_range_does_not_leak_other_clip(tmp_path) -> None:
    """Regression test: a Compound Clip (empty file_path) in Mark In/Out must NOT fall back to an unrelated clip."""
    student_file = tmp_path / "Student_turning_notebook_page.mp4"
    student_file.write_bytes(b"fake-mp4")

    context_snap = {
        "timeline_fps": 24.0,
        "timeline_width": 1920,
        "timeline_height": 1080,
        "playhead_sec": 23.2,
        "has_mark_in_out": True,
        "mark_in_sec": 23.2,
        "mark_out_sec": 27.0,
        "items": [
            {
                "clip_index": 0,
                "name": "FaceCam",
                "file_path": "",  # Compound Clip has no local file path
                "tl_start": 23.2,
                "tl_end": 27.0,
                "src_start_frame": 0,
                "clip_fps": 24.0,
                "in_marked_range": True,
            },
            {
                "clip_index": 1,
                "name": "Student_turning_notebook_page.mp4",
                "file_path": str(student_file),
                "tl_start": 32.6,
                "tl_end": 36.6,
                "src_start_frame": 0,
                "clip_fps": 24.0,
                "in_marked_range": False,
            },
        ],
        "bg_clip": None,
    }

    async def fake_execute(action: str, payload: dict) -> dict:
        if action == "get_frame_mask_context":
            return context_snap
        if action == "export_frame_mask_stills":
            # Simulate Resolve writing the exported still for FaceCam
            fg_path = payload["fgPath"]
            assert fg_path.endswith(".jpg")
            with open(fg_path, "wb") as fh:
                fh.write(b"\xff\xd8\xff\xe0fake-jpeg")
            return {"fg_exported": True, "bg_exported": False}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.frame_mask_routes.bridge_manager") as mock_bm,
        patch("app.api.frame_mask_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(side_effect=fake_execute)

        res = client.post(
            "/api/frame-mask/preview-frame",
            json={
                "track_index": 5,
                "bg_track_index": 1,
                "use_mark_in_out": True,
                "include_background": True,
            },
        )

    assert res.status_code == 200
    body = res.json()
    assert body["fg_clip_name"] == "FaceCam"
    assert 23.2 <= body["sample_time_sec"] <= 27.0
    assert body["fg_preview_url"].startswith("/api/frame-mask/preview/")


def test_wysiwyg_9x16_exact_params_and_lua_edit_transform_neutralization() -> None:
    """Regression test: 9:16 circle matches preview 1:1 and Lua neutralizes Edit-page Transform."""
    from pathlib import Path

    params = FrameMaskParams(
        shape_type="circle",
        mask_width=0.78,
        mask_height=0.78,
        lock_square=True,
        inner_pan_x=-0.07,
        inner_pan_y=0.0,
        inner_zoom=1.62,
        outer_scale=0.45,
        pos_x=0.81,
        pos_y=0.76,
        border_enabled=True,
        border_width_px=6.0,
        shadow_enabled=True,
        shadow_opacity=0.45,
        shadow_blur=0.035,
        shadow_offset_y=0.015,
    )
    payload = compute_fusion_mask_payload(params, timeline_width=1080, timeline_height=1920)

    assert payload["fusionMaskTool"] == "EllipseMask"
    assert payload["maskWidth"] == pytest.approx(0.78, abs=1e-4)
    assert payload["maskHeight"] == pytest.approx(0.78, abs=1e-4)
    assert payload["innerCenterX"] == pytest.approx(0.43, abs=1e-4)
    assert payload["innerCenterY"] == pytest.approx(0.50, abs=1e-4)
    assert payload["innerZoom"] == pytest.approx(1.62, abs=1e-4)
    assert payload["placeCenterX"] == pytest.approx(0.81, abs=1e-4)
    assert payload["placeCenterY"] == pytest.approx(0.24, abs=1e-4)
    assert payload["outerScale"] == pytest.approx(0.45, abs=1e-4)
    assert payload["borderWidth"] == pytest.approx(6.0 / 1080.0, abs=1e-5)
    assert payload["shadowOffsetX"] == pytest.approx(0.5, abs=1e-4)
    assert payload["shadowOffsetY"] == pytest.approx(0.485, abs=1e-4)

    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    lua_src = lua_path.read_text(encoding="utf-8")
    assert "local function _get_edit_transform(item)" in lua_src
    assert "local function _reset_edit_transform(item)" in lua_src
    assert "local function _set_edit_transform(item, tf)" in lua_src
    assert '"SilenceCut.FM.OrigEditTransform"' in lua_src
    # Verify Fusion Merge scales native or cropped recordings into timeline canvas (single-pass for static presets)
    assert "fit_merge_scale = math.min(tl_width / eff_w, tl_height / eff_h)" in lua_src
    assert 'cutout:SetInput("Size", cutout_scale)' in lua_src
    assert 'clear_bg:SetInput("Width", tl_width)' in lua_src
    assert "local retime_ratio = render_span / math.max(1, clip_len_frames)" in lua_src
    # Verify Source Crop Fusion node, OBS 3840x1080 split-crop aspect guard, and clean undo upstream lookup
    assert '"SilenceCut_FM_SourceCrop"' in lua_src
    assert 'comp:AddTool("Crop"' in lua_src
    assert 'TOOLS_Name = "SilenceCut_FM_SourceCrop"' in lua_src
    assert "local obs_split_preset = (payload.obsSplitPreset == true)" in lua_src
    assert "if clip_src_crop_enabled and obs_split_preset and eff_w > 0 and eff_h > 0 and (eff_w / eff_h) < 2.4 then" in lua_src
    # Verify Shadow is applied AFTER PlaceXF so shadow tracks outerScale & placement 1:1
    assert lua_src.index('TOOLS_Name = "SilenceCut_FM_PlaceXF"') < lua_src.index(
        'TOOLS_Name = "SilenceCut_FM_Shadow"'
    )
    # Verify DaVinci Resolve AddFusionComp() unprimed-comp workaround is wired
    assert (
        "local function _ensure_active_fusion_comp(" in lua_src
        or "_ensure_active_fusion_comp = function(" in lua_src
    )
    assert "item:ExportFusionComp(temp_export," in lua_src
    assert "item:ExportFusionComp(unique_path, comp_idx)" in lua_src
    assert "item:ImportFusionComp(import_src)" in lua_src
    assert "item:LoadFusionCompByName(new_name)" in lua_src
    assert "item:DeleteFusionCompByName(os)" in lua_src
    assert '"SilenceCut.FM.Primed"' in lua_src


def test_ensure_base_fusion_comp_creates_valid_resolve_template(tmp_path) -> None:
    """Regression test: backend writes a valid minimal MediaIn1->MediaOut1 .comp for ImportFusionComp."""
    base_comp, export_comp = ensure_base_fusion_comp(tmp_path)
    assert base_comp.is_file()
    assert base_comp.name == "silencecut_base.comp"
    assert export_comp.name == "silencecut_export_tmp.comp"
    text = base_comp.read_text(encoding="utf-8")
    assert "Composition {" in text
    assert "MediaIn1 = MediaIn" in text
    assert "MediaOut1 = MediaOut" in text
    assert 'SourceOp = "MediaIn1"' in text


def test_obs_presets_and_source_crop_payload_clamping() -> None:
    """Verify built-in 3840x1080 OBS presets and safe clamping of overlapping crop edges."""
    obs_mac = next(p for p in FRAME_MASK_PRESETS if p.id == "obs_macos_screen")
    mac_payload = compute_fusion_mask_payload(obs_mac.params, timeline_width=1920, timeline_height=1080)
    assert mac_payload["sourceCropEnabled"] is True
    assert mac_payload["sourceCropLeft"] == pytest.approx(0.5337, abs=1e-4)
    assert mac_payload["sourceCropRight"] == pytest.approx(0.0337, abs=1e-4)
    assert mac_payload["sourceCropTop"] == pytest.approx(0.0, abs=1e-4)
    assert mac_payload["sourceCropBottom"] == pytest.approx(0.0, abs=1e-4)
    assert mac_payload["fitToSourceAspect"] is True
    assert mac_payload["fusionMaskTool"] == "RectangleMask"

    obs_cam = next(p for p in FRAME_MASK_PRESETS if p.id == "obs_facecam")
    cam_payload = compute_fusion_mask_payload(obs_cam.params, timeline_width=1920, timeline_height=1080)
    assert cam_payload["sourceCropEnabled"] is True
    assert cam_payload["sourceCropLeft"] == pytest.approx(0.0, abs=1e-4)
    assert cam_payload["sourceCropRight"] == pytest.approx(0.50, abs=1e-4)
    assert cam_payload["fusionMaskTool"] == "EllipseMask"

    # Clamping: overlapping left+right or top+bottom must leave at least 5% frame
    overlapped = FrameMaskParams(
        source_crop_left=0.70,
        source_crop_right=0.60,
        source_crop_top=0.80,
        source_crop_bottom=0.50,
    )
    clamped = compute_fusion_mask_payload(overlapped, timeline_width=1920, timeline_height=1080)
    assert clamped["sourceCropEnabled"] is True
    assert clamped["sourceCropLeft"] + clamped["sourceCropRight"] <= 0.9501
    assert clamped["sourceCropTop"] + clamped["sourceCropBottom"] <= 0.9501


def test_compound_clip_preview_returns_timeline_source_dimensions(tmp_path) -> None:
    """Regression test: Compound Clip (no file_path, no Resolution prop) must report timeline dims, not None."""
    context_snap = {
        "timeline_fps": 24.0,
        "timeline_width": 1920,
        "timeline_height": 1080,
        "playhead_sec": 8.5,
        "has_mark_in_out": True,
        "mark_in_sec": 7.3,
        "mark_out_sec": 10.7,
        "items": [
            {
                "clip_index": 0,
                "name": "FaceCam",
                "file_path": "",
                "tl_start": 7.3,
                "tl_end": 10.7,
                "src_start_frame": 0,
                "clip_fps": 24.0,
                "source_width": None,
                "source_height": None,
                "in_marked_range": True,
            }
        ],
        "bg_clip": None,
    }

    async def fake_execute(action: str, payload: dict) -> dict:
        if action == "get_frame_mask_context":
            return context_snap
        if action == "export_frame_mask_stills":
            with open(payload["fgPath"], "wb") as fh:
                fh.write(b"\xff\xd8\xff\xe0fake-jpeg")
            return {"fg_exported": True, "bg_exported": False}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.frame_mask_routes.bridge_manager") as mock_bm,
        patch("app.api.frame_mask_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(side_effect=fake_execute)

        res = client.post(
            "/api/frame-mask/preview-frame",
            json={
                "track_index": 3,
                "bg_track_index": 1,
                "use_mark_in_out": True,
                "include_background": False,
            },
        )

    assert res.status_code == 200
    body = res.json()
    assert body["fg_clip_name"] == "FaceCam"
    assert body["fg_source_width"] == 1920
    assert body["fg_source_height"] == 1080


def test_obs_facecam_preset_does_not_half_crop_16x9_compound_clip() -> None:
    """Regression test: applying obs_facecam (50% split-crop) to a 1920x1080 clip must NOT cut the facecam in half."""
    obs_cam = next(p for p in FRAME_MASK_PRESETS if p.id == "obs_facecam")

    # On a true 3840x1080 OBS dual recording, keep the 50% split crop
    dual_payload = compute_fusion_mask_payload(
        obs_cam.params,
        timeline_width=1920,
        timeline_height=1080,
        source_width=3840,
        source_height=1080,
    )
    assert dual_payload["sourceCropEnabled"] is True
    assert dual_payload["sourceCropRight"] == pytest.approx(0.50, abs=1e-4)

    # On a 1920x1080 FaceCam Compound Clip, skip the 3840x1080 split crop so facecam stays centered
    single_payload = compute_fusion_mask_payload(
        obs_cam.params,
        timeline_width=1920,
        timeline_height=1080,
        source_width=1920,
        source_height=1080,
    )
    assert single_payload["sourceCropEnabled"] is False
    assert single_payload["sourceCropLeft"] == pytest.approx(0.0, abs=1e-4)
    assert single_payload["sourceCropRight"] == pytest.approx(0.0, abs=1e-4)

    # Manual custom crop on a 1920x1080 clip must STILL be honored (preset_id == "custom")
    custom_crop = FrameMaskParams(
        preset_id="custom",
        shape_type="rounded_rect",
        source_crop_left=0.10,
        source_crop_right=0.10,
    )
    custom_payload = compute_fusion_mask_payload(
        custom_crop,
        timeline_width=1920,
        timeline_height=1080,
        source_width=1920,
        source_height=1080,
    )
    assert custom_payload["sourceCropEnabled"] is True
    assert custom_payload["sourceCropLeft"] == pytest.approx(0.10, abs=1e-4)
    assert custom_payload["sourceCropRight"] == pytest.approx(0.10, abs=1e-4)


def test_base_fusion_comp_range_upgrade_and_stale_export_pruning(tmp_path) -> None:
    """Regression: base comp uses 1M-frame range, upgrades stale 1000-frame templates, and prunes old temp exports."""
    import os
    import time

    base_path = tmp_path / "silencecut_base.comp"
    base_path.write_text("Composition { RenderRange = { 0, 1000 }, GlobalRange = { 0, 1000 } }", encoding="utf-8")

    stale_tmp = tmp_path / "silencecut_export_tmp_fm_100_1.comp"
    fresh_tmp = tmp_path / "silencecut_export_tmp_fm_999_2.comp"
    stale_tmp.write_text("stale", encoding="utf-8")
    fresh_tmp.write_text("fresh", encoding="utf-8")
    old_mtime = time.time() - 1200.0
    os.utime(stale_tmp, (old_mtime, old_mtime))

    base_comp, export_comp = ensure_base_fusion_comp(tmp_path)
    text = base_comp.read_text(encoding="utf-8")
    assert "RenderRange = { 0, 1000000 }" in text
    assert "GlobalRange = { 0, 1000000 }" in text
    assert export_comp.name == "silencecut_export_tmp.comp"
    assert not stale_tmp.exists()
    assert fresh_tmp.exists()


def test_frame_mask_remove_passes_export_comp_path_and_lua_commits_persistence() -> None:
    """Regression: remove route passes exportCompPath and Lua commits comps + enforces FM -> DZ topology."""
    from pathlib import Path

    with patch("app.api.frame_mask_routes.bridge_manager") as mock_bm:
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(
            return_value={"status": "ok", "track_index": 2, "removed_clips": 1}
        )
        res = client.post("/api/frame-mask/remove", json={"track_index": 2})
        assert res.status_code == 200
        sent = mock_bm.execute_command.call_args.args[1]
        assert sent["exportCompPath"].endswith("silencecut_export_tmp.comp")

    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    lua_src = lua_path.read_text(encoding="utf-8")
    assert "_commit_fusion_comp = function(" in lua_src
    assert "_get_best_fusion_comp = function(" in lua_src
    assert "_make_unique_comp_path(" in lua_src
    assert "_find_downstream_inputs = function(" in lua_src
    assert "_find_frame_mask_tail(" in lua_src
    # Non-destructive guard: never overwrite custom nodes with base_comp_path
    assert "if not import_src and (not has_custom) and base_comp_path" in lua_src
    # FM -> DZ golden topology invariant
    assert 'local dz_tool = comp:FindTool("SilenceCut_DynamicZoom")' in lua_src
    assert "target_downstream_in:ConnectTo(final_out)" in lua_src
    # Post-build commit with verification & rollback
    assert '"verify_missing:"' in lua_src
    assert 'comp:Save()' in lua_src
    # Resolve Fusion LuaJIT sandbox does not expose global `io`; never call bare io.open()
    assert "local f_chk = io.open(" not in lua_src
    assert "_safe_file_exists(" in lua_src
    assert "_safe_remove_file(" in lua_src


# ── TDD Tests for Bugs 1, 2, and 3 ───────────────────────────────────────────


def test_bug3_lua_commit_saves_loaded_comp_renames_and_supports_restore() -> None:
    """Bug 3 (CRITICAL): Lua _commit_fusion_comp must save loaded_comp, rename back, and expose restore_frame_mask_comp."""
    from pathlib import Path

    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    lua_src = lua_path.read_text(encoding="utf-8")

    # After importing & loading, Lua must rename back to original name when supported AND call loaded_comp:Save()
    assert "loaded_comp:Save()" in lua_src
    assert "RenameFusionCompByName" in lua_src
    # Must support saving a persistent .comp backup when persistCompDir is provided
    assert "persistCompDir" in lua_src
    # Must expose restore_frame_mask_comp bridge action to recover comps dropped by Resolve
    assert "handle_restore_frame_mask_comp" in lua_src
    assert 'action == "restore_frame_mask_comp"' in lua_src
    # _save_current_project must return boolean status so callers know if pm:SaveProject() succeeded
    assert "project_saved" in lua_src


def test_bug3_vault_persists_applied_state_auto_restores_on_context_and_clears_on_remove(tmp_path) -> None:
    """Bug 3 (CRITICAL): Applied Frame & Mask clips persist to disk, auto-restore if dropped, and clear on remove."""
    from app.core.frame_mask_engine import (
        load_applied_frame_mask_state,
        remove_applied_frame_mask_records,
        save_applied_frame_mask_records,
    )

    state_dir = tmp_path / "frame_mask"
    # 1. Persist applied clip state
    save_applied_frame_mask_records(
        state_dir,
        timeline_name="MainEdit",
        track_index=2,
        records=[
            {
                "clip_index": 0,
                "name": "FaceCam",
                "tl_start": 10.0,
                "tl_end": 25.0,
                "comp_path": str(state_dir / "comps" / "v2_c0.comp"),
                "fusion_cfg": {"fusionMaskTool": "EllipseMask"},
            }
        ],
    )
    loaded = load_applied_frame_mask_state(state_dir)
    assert loaded["timelines"]["MainEdit"]["tracks"]["2"][0]["name"] == "FaceCam"

    # 2. Simulate reopening Resolve where clip lost its Frame & Mask (has_frame_mask=False)
    comp_file = state_dir / "comps" / "v2_c0.comp"
    comp_file.parent.mkdir(parents=True, exist_ok=True)
    comp_file.write_text("Composition { Tools = ordered() {} }", encoding="utf-8")

    context_calls = 0

    async def fake_execute(action: str, payload: dict) -> dict:
        nonlocal context_calls
        if action == "get_frame_mask_context":
            context_calls += 1
            return {
                "project_name": "DemoProj",
                "timeline_name": "MainEdit",
                "timeline_fps": 24.0,
                "timeline_width": 1920,
                "timeline_height": 1080,
                "track_index": 2,
                "bg_track_index": 1,
                "video_track_count": 3,
                "playhead_sec": 12.0,
                "has_mark_in_out": False,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "FaceCam",
                        "tl_start": 10.0,
                        "tl_end": 25.0,
                        "has_fusion_comp": context_calls > 1,
                        "has_frame_mask": context_calls > 1,
                    }
                ],
            }
        if action == "restore_frame_mask_comp":
            assert payload["trackIndex"] == 2
            assert payload["compPath"] == str(comp_file)
            return {"status": "ok", "restored_clips": 1}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.frame_mask_routes.bridge_manager") as mock_bm,
        patch("app.api.frame_mask_routes.get_project_media_dir", return_value=state_dir),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(side_effect=fake_execute)

        res = client.get("/api/frame-mask/context?track_index=2&bg_track_index=1")
        assert res.status_code == 200
        body = res.json()
        assert body["auto_restored_clips"] == 1
        assert body["clips"][0]["has_frame_mask"] is True

    # 3. Explicit remove deletes persisted records and .comp backup
    removed_n = remove_applied_frame_mask_records(
        state_dir,
        timeline_name="MainEdit",
        track_index=2,
        clip_indices=[0],
    )
    assert removed_n == 1
    assert not comp_file.exists()
    after_rm = load_applied_frame_mask_state(state_dir)
    assert after_rm["timelines"]["MainEdit"]["tracks"].get("2", []) == []


def test_bug1_preview_cache_busting_headers_and_lua_mark_in_out_sync(tmp_path) -> None:
    """Bug 1: Preview URLs must carry cache-busting ?v= + Cache-Control: no-store, and Lua must use _get_mark_in_out_info."""
    from pathlib import Path

    context_snap = {
        "timeline_fps": 24.0,
        "timeline_width": 1920,
        "timeline_height": 1080,
        "playhead_sec": 42.0,
        "has_mark_in_out": True,
        "mark_in_sec": 40.0,
        "mark_out_sec": 45.0,
        "items": [
            {
                "clip_index": 0,
                "name": "OldClip",
                "file_path": "",
                "tl_start": 5.0,
                "tl_end": 12.0,
                "in_marked_range": False,
            },
            {
                "clip_index": 1,
                "name": "NewMarkedClip",
                "file_path": "",
                "tl_start": 39.0,
                "tl_end": 48.0,
                "in_marked_range": True,
            },
        ],
        "bg_clip": None,
    }

    async def fake_execute(action: str, payload: dict) -> dict:
        if action == "get_frame_mask_context":
            return context_snap
        if action == "export_frame_mask_stills":
            with open(payload["fgPath"], "wb") as fh:
                fh.write(b"\xff\xd8\xff\xe0fresh-jpeg")
            return {"fg_exported": True, "bg_exported": False}
        raise AssertionError(f"Unexpected action: {action}")

    with (
        patch("app.api.frame_mask_routes.bridge_manager") as mock_bm,
        patch("app.api.frame_mask_routes.get_project_media_dir", return_value=tmp_path),
    ):
        mock_bm.is_connected.return_value = True
        mock_bm.execute_command = AsyncMock(side_effect=fake_execute)

        res = client.post(
            "/api/frame-mask/preview-frame",
            json={
                "track_index": 2,
                "bg_track_index": 1,
                "use_mark_in_out": True,
                "include_background": False,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["fg_clip_name"] == "NewMarkedClip"
        assert "?v=" in body["fg_preview_url"]

        # Stream endpoint must send Cache-Control: no-store
        stream_path = body["fg_preview_url"].split("?")[0]
        with patch("app.api.frame_mask_routes.find_job_media_file", return_value=next(tmp_path.glob("fg_*.jpg"))):
            img_res = client.get(stream_path)
            assert img_res.status_code == 200
            assert "no-store" in img_res.headers.get("cache-control", "").lower()

    # Verify Lua Frame & Mask uses unified _get_mark_in_out_info (checks both video & audio marks)
    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    lua_src = lua_path.read_text(encoding="utf-8")
    fn_start = lua_src.index("local function handle_get_frame_mask_context")
    fn_end = lua_src.index("\nlocal function ", fn_start + 50)
    assert "_get_mark_in_out_info(" in lua_src[fn_start:fn_end]

    # Verify export_frame_mask_stills clears stale files before exporting
    stills_start = lua_src.index("local function handle_export_frame_mask_stills")
    stills_end = lua_src.index("\nlocal function ", stills_start + 50)
    assert "_safe_remove_file(" in lua_src[stills_start:stills_end]


def test_bug2_lua_frame_mask_preserves_32bit_depth_and_lanczos_filter() -> None:
    """Bug 2: Frame & Mask Fusion nodes must use Depth=4 (32-bit float) and numeric FilterMethod=8 (Lanczos)."""
    from pathlib import Path

    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    lua_src = lua_path.read_text(encoding="utf-8")
    fm_start = lua_src.index("local function handle_apply_frame_mask")
    fm_end = lua_src.index("local function handle_remove_frame_mask", fm_start)
    fm_block = lua_src[fm_start:fm_end]

    assert 'clear_bg:SetInput("Depth", 4)' in fm_block
    assert 'border_bg:SetInput("Depth", 4)' in fm_block
    assert "_set_lanczos_filter(inner_xf)" in fm_block
    assert "_set_lanczos_filter(cutout)" in fm_block
    assert "_set_lanczos_filter(b_merge)" in fm_block
    assert "_set_lanczos_filter(place_xf)" in fm_block
    assert 'SetInput("FilterMethod", "Lanczos")' not in fm_block




