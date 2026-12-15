"""Comprehensive tests for Dynamic Zoom mathematical curve engine, Fusion expressions, API routes, and Resolve Lua bridge."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.bridge.manager import bridge_manager
from app.models.schemas import BridgeRegisterRequest
from app.core.dynamic_zoom_engine import (
    DYNAMIC_ZOOM_PRESETS,
    apply_easing,
    build_fusion_size_expression,
    compute_total_cycle_sec,
    evaluate_zoom_at_time,
    sample_zoom_curve,
)
from app.core.dynamic_zoom_schemas import DynamicZoomParams
from app.main import app


@pytest.mark.parametrize("easing", ["smootherstep", "cosine", "smoothstep"])
def test_easing_curves_are_bounded_monotonic_and_zero_slope_at_edges(easing: str) -> None:
    """All easing curves must start at 0, end at 1, increase monotonically, and have ~0 slope at edges."""
    assert apply_easing(0.0, easing) == pytest.approx(0.0, abs=1e-9)
    assert apply_easing(0.5, easing) == pytest.approx(0.5, abs=1e-9)
    assert apply_easing(1.0, easing) == pytest.approx(1.0, abs=1e-9)

    # Monotonicity across 100 steps
    vals = [apply_easing(i / 100.0, easing) for i in range(101)]
    assert all(vals[i] <= vals[i + 1] + 1e-12 for i in range(100))

    # Zero-derivative smoothness at boundaries (ease-in / ease-out, never linear snap)
    eps = 1e-3
    start_slope = (apply_easing(eps, easing) - apply_easing(0.0, easing)) / eps
    end_slope = (apply_easing(1.0, easing) - apply_easing(1.0 - eps, easing)) / eps
    assert start_slope < 0.01
    assert end_slope < 0.01


def test_hold_zoom_hold_cycle_phases_and_strict_bounds() -> None:
    """Hold -> Smooth Zoom In -> Hold -> Smooth Zoom Out must hit exact phases and stay within [min, max]."""
    params = DynamicZoomParams(
        pattern="hold_zoom_hold",
        easing="smootherstep",
        min_zoom=1.00,
        max_zoom=1.08,
        hold_out_sec=2.0,
        zoom_in_sec=1.6,
        hold_in_sec=1.2,
        zoom_out_sec=1.6,
    )
    assert compute_total_cycle_sec(params) == pytest.approx(6.4, abs=1e-4)

    # Hold at base
    z0, p0 = evaluate_zoom_at_time(0.5, params)
    assert p0 == "hold_out"
    assert z0 == pytest.approx(1.00, abs=1e-5)

    # Midpoint of smooth zoom in (2.0 + 0.8 = 2.8s) -> exactly 1.04
    z_in, p_in = evaluate_zoom_at_time(2.8, params)
    assert p_in == "zoom_in"
    assert z_in == pytest.approx(1.04, abs=1e-4)

    # Hold at peak (3.6s to 4.8s)
    z_peak, p_peak = evaluate_zoom_at_time(4.2, params)
    assert p_peak == "hold_in"
    assert z_peak == pytest.approx(1.08, abs=1e-5)

    # Midpoint of smooth zoom out (4.8 + 0.8 = 5.6s) -> exactly 1.04
    z_out, p_out = evaluate_zoom_at_time(5.6, params)
    assert p_out == "zoom_out"
    assert z_out == pytest.approx(1.04, abs=1e-4)

    # Second cycle wraps cleanly at 6.4s + 0.5s = 6.9s
    z_wrap, p_wrap = evaluate_zoom_at_time(6.9, params)
    assert p_wrap == "hold_out"
    assert z_wrap == pytest.approx(1.00, abs=1e-5)

    # Dense sample check: never exceeds [min_zoom, max_zoom]
    curve = sample_zoom_curve(params, preview_duration_sec=15.0, sample_count=200)
    assert len(curve) == 200
    assert all(1.00 - 1e-5 <= pt.zoom <= 1.08 + 1e-5 for pt in curve)


def test_continuous_breathe_and_start_delay() -> None:
    """Continuous breathe pattern oscillates smoothly and honors start_delay_sec."""
    params = DynamicZoomParams(
        pattern="continuous_breathe",
        easing="cosine",
        min_zoom=1.00,
        max_zoom=1.06,
        cycle_sec=8.0,
        start_delay_sec=3.0,
    )
    z_delay, p_delay = evaluate_zoom_at_time(1.5, params)
    assert p_delay == "delay"
    assert z_delay == pytest.approx(1.00, abs=1e-5)

    # Half-cycle after delay (3.0 + 4.0 = 7.0s) reaches peak 1.06
    z_peak, _ = evaluate_zoom_at_time(7.0, params)
    assert z_peak == pytest.approx(1.06, abs=1e-4)


@pytest.mark.parametrize("pattern", ["hold_zoom_hold", "continuous_breathe", "punch_ease"])
@pytest.mark.parametrize("easing", ["smootherstep", "cosine", "smoothstep"])
def test_fusion_expression_structure_is_valid_lua_block(pattern: str, easing: str) -> None:
    """Generated Fusion Simple Expression uses ':' Lua block, baked start token, and clean return."""
    params = DynamicZoomParams(pattern=pattern, easing=easing, min_zoom=1.0, max_zoom=1.09)
    expr = build_fusion_size_expression(params, fps=24.0)
    assert expr.startswith(":local t = (time - 0)")
    assert "comp.RenderStart" not in expr
    assert "return 1.00000 + 0.09000 * u" in expr
    assert "math.floor" in expr
    assert "NaN" not in expr
    baked = build_fusion_size_expression(params, fps=24.0, render_start_expr="__RENDER_START__")
    assert baked.startswith(":local t = (time - __RENDER_START__)")


def test_dynamic_zoom_api_presets_preview_apply_and_remove() -> None:
    """End-to-end FastAPI test for presets, curve preview, context, apply, and remove endpoints."""
    client = TestClient(app)

    # 1. Presets
    presets_res = client.get("/api/dynamic-zoom/presets")
    assert presets_res.status_code == 200
    presets = presets_res.json()
    assert len(presets) == len(DYNAMIC_ZOOM_PRESETS)
    assert presets[0]["id"] == "creator_hold_zoom"

    # 2. Curve preview
    prev_res = client.post(
        "/api/dynamic-zoom/preview-curve",
        json={"fps": 30.0, "preview_duration_sec": 12.0, "sample_count": 60},
    )
    assert prev_res.status_code == 200
    prev_data = prev_res.json()
    assert prev_data["total_cycle_sec"] == pytest.approx(6.4, abs=1e-3)
    assert len(prev_data["points"]) == 60
    assert prev_data["fusion_expression"].startswith(":local t =")

    # Register mock Resolve bridge
    bridge_manager.register(
        BridgeRegisterRequest(
            product="DaVinci Resolve",
            version="21.2.0",
            project_name="ZoomTestProj",
            timeline_name="MainTL",
            timeline_fps=24.0,
        )
    )

    # 3. Context inspection
    mock_ctx = {
        "project_name": "ZoomTestProj",
        "timeline_name": "MainTL",
        "timeline_fps": 24.0,
        "track_index": 1,
        "video_track_count": 3,
        "items": [
            {
                "clip_index": 0,
                "name": "Facecam Compound Clip 1",
                "tl_start": 0.0,
                "tl_end": 42.5,
                "has_fusion_comp": True,
                "has_dynamic_zoom": False,
            }
        ],
    }
    with patch.object(bridge_manager, "execute_command", new=AsyncMock(return_value=mock_ctx)):
        ctx_res = client.get("/api/dynamic-zoom/context?track_index=1")
    assert ctx_res.status_code == 200
    ctx_data = ctx_res.json()
    assert ctx_data["connected"] is True
    assert ctx_data["total_duration_sec"] == pytest.approx(42.5, abs=1e-3)
    assert ctx_data["clips"][0]["name"] == "Facecam Compound Clip 1"

    # 4. Apply Dynamic Zoom across track
    mock_apply = {"applied_clips": 1, "skipped_clips": 0, "project_saved": True}
    with patch.object(
        bridge_manager, "execute_command", new=AsyncMock(return_value=mock_apply)
    ) as exec_mock:
        apply_res = client.post(
            "/api/dynamic-zoom/apply",
            json={
                "track_index": 1,
                "timeline_fps": 24.0,
                "params": {"pattern": "hold_zoom_hold", "max_zoom": 1.09},
            },
        )
    assert apply_res.status_code == 200
    apply_data = apply_res.json()
    assert apply_data["applied_clips"] == 1
    assert exec_mock.await_args.args[0] == "apply_dynamic_zoom"
    dispatched = exec_mock.await_args.args[1]
    assert dispatched["nodeName"] == "SilenceCut_DynamicZoom"
    assert dispatched["edgeMode"] == 2
    assert dispatched["minZoom"] == pytest.approx(1.0, abs=1e-5)
    assert dispatched["maxZoom"] == pytest.approx(1.09, abs=1e-5)
    assert dispatched["pattern"] == "hold_zoom_hold"
    assert dispatched["fps"] == pytest.approx(24.0, abs=1e-4)
    assert ":local t = (time - __RENDER_START__)" in dispatched["sizeExpression"]

    # 5. Remove Dynamic Zoom
    mock_remove = {"removed_clips": 1, "project_saved": True}
    with patch.object(
        bridge_manager, "execute_command", new=AsyncMock(return_value=mock_remove)
    ) as rem_mock:
        rem_res = client.post("/api/dynamic-zoom/remove", json={"track_index": 1})
    assert rem_res.status_code == 200
    assert rem_res.json()["removed_clips"] == 1
    assert rem_mock.await_args.args[0] == "remove_dynamic_zoom"


def test_silencecut_lua_wires_dynamic_zoom_and_autosaves() -> None:
    """Verify SilenceCut.lua implements BezierSpline + expression fallback, Mark In/Out scoping, and auto-save."""
    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    src = lua_path.read_text(encoding="utf-8")

    assert "handle_get_dynamic_zoom_context" in src
    assert "handle_apply_dynamic_zoom" in src
    assert "handle_remove_dynamic_zoom" in src
    assert "apply_dynamic_zoom = true" in src
    assert "remove_dynamic_zoom = true" in src
    assert "_build_dynamic_zoom_keyframes" in src
    assert "comp:BezierSpline()" in src
    assert "_find_tool_input" in src
    assert "verified_peak_zoom" in src
    assert "SetExpression(baked_expr)" in src
    assert "_ensure_active_fusion_comp" in src
    assert "skip_fm_cleanup" in src
    assert "SilenceCut.SC.Primed" in src
    assert "GetMarkInOut" in src
    assert "is_partial_subrange" in src
    assert "in_marked_range" in src
    # Lua lexical scoping check: _ensure_active_fusion_comp must be declared before handle_apply_dynamic_zoom calls it
    decl_pos = src.find("local _ensure_active_fusion_comp")
    call_pos = src.find("_ensure_active_fusion_comp(item, base_comp_path, export_comp_path, true)")
    assert decl_pos != -1 and call_pos != -1 and decl_pos < call_pos
    assert "_ensure_active_fusion_comp = function(" in src


def test_dynamic_zoom_mark_in_out_and_selected_clips_scoping() -> None:
    """Dynamic Zoom supports Mark In/Out + Track scoping and Selected Clips scoping for screen recordings."""
    client = TestClient(app)
    bridge_manager.register(
        BridgeRegisterRequest(
            product="DaVinci Resolve",
            version="21.2.0",
            project_name="ScreenRecProj",
            timeline_name="MainTL",
            timeline_fps=30.0,
        )
    )

    # 1. Context returns Mark In/Out bounds and per-clip in_marked_range flags
    mock_ctx = {
        "project_name": "ScreenRecProj",
        "timeline_name": "MainTL",
        "timeline_fps": 30.0,
        "track_index": 3,
        "video_track_count": 5,
        "has_mark_in_out": True,
        "mark_in_sec": 23.2,
        "mark_out_sec": 27.0,
        "items": [
            {
                "clip_index": 0,
                "name": "Intro Screen.mov",
                "tl_start": 0.0,
                "tl_end": 12.0,
                "has_fusion_comp": False,
                "has_dynamic_zoom": False,
                "in_marked_range": False,
            },
            {
                "clip_index": 1,
                "name": "Screen Recording 2026-12-06.mov",
                "tl_start": 20.0,
                "tl_end": 32.0,
                "has_fusion_comp": True,
                "has_dynamic_zoom": False,
                "in_marked_range": True,
            },
        ],
    }
    with patch.object(bridge_manager, "execute_command", new=AsyncMock(return_value=mock_ctx)):
        ctx_res = client.get("/api/dynamic-zoom/context?track_index=3")
    assert ctx_res.status_code == 200
    ctx_data = ctx_res.json()
    assert ctx_data["has_mark_in_out"] is True
    assert ctx_data["mark_in_sec"] == pytest.approx(23.2, abs=1e-3)
    assert ctx_data["mark_out_sec"] == pytest.approx(27.0, abs=1e-3)
    assert ctx_data["clips"][0]["in_marked_range"] is False
    assert ctx_data["clips"][1]["in_marked_range"] is True

    # 2. Apply scoped to Mark In/Out on Track V3
    mock_apply_marked = {
        "applied_clips": 1,
        "skipped_clips": 0,
        "scoped_to_mark_in_out": True,
        "project_saved": True,
    }
    with patch.object(
        bridge_manager, "execute_command", new=AsyncMock(return_value=mock_apply_marked)
    ) as exec_mock:
        apply_res = client.post(
            "/api/dynamic-zoom/apply",
            json={
                "track_index": 3,
                "scope": "marked_range",
                "use_mark_in_out": True,
                "mark_in_sec": 23.2,
                "mark_out_sec": 27.0,
                "timeline_fps": 30.0,
                "params": {"pattern": "hold_zoom_hold", "max_zoom": 1.12},
            },
        )
    assert apply_res.status_code == 200
    apply_data = apply_res.json()
    assert apply_data["scoped_to_mark_in_out"] is True
    assert "within Mark In/Out" in apply_data["message"]
    dispatched = exec_mock.await_args.args[1]
    assert dispatched["scope"] == "marked_range"
    assert dispatched["useMarkInOut"] is True
    assert dispatched["markInSec"] == pytest.approx(23.2, abs=1e-3)
    assert dispatched["markOutSec"] == pytest.approx(27.0, abs=1e-3)
    assert "baseCompPath" in dispatched
    assert "exportCompPath" in dispatched

    # 3. Apply and Remove scoped to specific clip_indices=[1]
    mock_apply_sel = {
        "applied_clips": 1,
        "skipped_clips": 0,
        "scoped_to_mark_in_out": False,
        "project_saved": True,
    }
    with patch.object(
        bridge_manager, "execute_command", new=AsyncMock(return_value=mock_apply_sel)
    ) as sel_mock:
        sel_res = client.post(
            "/api/dynamic-zoom/apply",
            json={
                "track_index": 3,
                "scope": "selected_clips",
                "clip_indices": [1],
                "use_mark_in_out": False,
                "timeline_fps": 30.0,
                "params": {"pattern": "hold_zoom_hold", "max_zoom": 1.08},
            },
        )
    assert sel_res.status_code == 200
    assert sel_mock.await_args.args[1]["scope"] == "selected_clips"
    assert sel_mock.await_args.args[1]["clipIndices"] == [1]

    mock_remove_sel = {"removed_clips": 1, "project_saved": True}
    with patch.object(
        bridge_manager, "execute_command", new=AsyncMock(return_value=mock_remove_sel)
    ) as rem_mock:
        rem_res = client.post(
            "/api/dynamic-zoom/remove",
            json={
                "track_index": 3,
                "scope": "selected_clips",
                "clip_indices": [1],
                "use_mark_in_out": False,
            },
        )
    assert rem_res.status_code == 200
    assert rem_res.json()["removed_clips"] == 1
    assert rem_mock.await_args.args[1]["scope"] == "selected_clips"
    assert rem_mock.await_args.args[1]["clipIndices"] == [1]
    assert rem_mock.await_args.args[1]["exportCompPath"].endswith("silencecut_export_tmp.comp")


def test_dynamic_zoom_lua_preserves_frame_mask_and_commits_comp() -> None:
    """Regression: Dynamic Zoom forces Canvas edge mode with Frame & Mask, commits comp, and preserves downstream wiring on removal."""
    lua_path = Path(__file__).resolve().parents[2] / "resolve" / "scripts" / "SilenceCut.lua"
    src = lua_path.read_text(encoding="utf-8")

    assert "local has_fm_in_comp = (#_find_frame_mask_tools(comp) > 0)" in src
    assert "local effective_edge_mode = has_fm_in_comp and 0 or edge_mode" in src
    assert '_commit_fusion_comp(item, comp, export_comp_path, { node_name }, "dz")' in src
    assert '_commit_fusion_comp(item, last_cleaned_comp, export_comp_path, {}, "rm_dz")' in src
    assert "if skip_fm_cleanup and has_custom then" in src
    assert "if render_end < render_start + clip_len_frames then" in src


