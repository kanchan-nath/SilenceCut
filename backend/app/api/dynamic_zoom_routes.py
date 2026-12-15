"""FastAPI routes for Dynamic Zoom (Native Fusion Transform Expression on Compound Clips / Tracks)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.dynamic_zoom_engine import (
    DYNAMIC_ZOOM_PRESETS,
    EDGE_MODE_TO_FUSION_INT,
    build_fusion_size_expression,
    compute_total_cycle_sec,
    sample_zoom_curve,
)
from app.core.dynamic_zoom_schemas import (
    DynamicZoomApplyRequest,
    DynamicZoomApplyResponse,
    DynamicZoomClipInfo,
    DynamicZoomContextResponse,
    DynamicZoomPresetInfo,
    DynamicZoomPreviewRequest,
    DynamicZoomPreviewResponse,
    DynamicZoomRemoveRequest,
    DynamicZoomRemoveResponse,
)
from app.core.frame_mask_engine import ensure_base_fusion_comp
from app.core.media_storage import get_project_media_dir

router = APIRouter(prefix="/api/dynamic-zoom", tags=["dynamic_zoom"])


@router.get("/presets", response_model=list[DynamicZoomPresetInfo])
async def list_dynamic_zoom_presets() -> list[DynamicZoomPresetInfo]:
    """Return built-in smooth Dynamic Zoom presets."""
    return DYNAMIC_ZOOM_PRESETS


@router.post("/preview-curve", response_model=DynamicZoomPreviewResponse)
async def preview_dynamic_zoom_curve(
    payload: DynamicZoomPreviewRequest,
) -> DynamicZoomPreviewResponse:
    """Compute sampled zoom-over-time curve points and native Fusion expression."""
    period = compute_total_cycle_sec(payload.params)
    expr = build_fusion_size_expression(payload.params, fps=payload.fps)
    points = sample_zoom_curve(
        payload.params,
        preview_duration_sec=payload.preview_duration_sec,
        sample_count=payload.sample_count,
    )
    return DynamicZoomPreviewResponse(
        total_cycle_sec=period,
        fusion_expression=expr,
        points=points,
    )


@router.get("/context", response_model=DynamicZoomContextResponse)
async def get_dynamic_zoom_context(
    track_index: int = Query(default=1, ge=1, le=16),
) -> DynamicZoomContextResponse:
    """Inspect clips (including Compound/Fusion clips) on a Resolve video track."""
    if not bridge_manager.is_connected():
        return DynamicZoomContextResponse(connected=False, track_index=track_index)

    try:
        snap = await bridge_manager.execute_command(
            "get_dynamic_zoom_context",
            {"track_index": track_index},
        )
    except BridgeUnavailableError:
        return DynamicZoomContextResponse(connected=False, track_index=track_index)
    except BridgeExecutionError as exc:
        if "Unsupported bridge action: get_dynamic_zoom_context" in str(exc):
            try:
                snap = await bridge_manager.execute_command(
                    "get_timeline_snapshot",
                    {"track_index": track_index},
                )
            except (BridgeUnavailableError, BridgeExecutionError) as fb_exc:
                raise HTTPException(status_code=502, detail=str(fb_exc)) from fb_exc
        else:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    tl_fps = float(snap.get("timeline_fps") or 24.0)
    raw_items = snap.get("items") or []
    clips: list[DynamicZoomClipInfo] = []
    total_dur = 0.0
    for idx, it in enumerate(raw_items):
        tl_start = max(0.0, float(it.get("tl_start") or 0.0))
        tl_end = max(tl_start, float(it.get("tl_end") or tl_start))
        dur = round(max(0.0, tl_end - tl_start), 3)
        total_dur += dur
        clips.append(
            DynamicZoomClipInfo(
                clip_index=int(it.get("clip_index", idx)),
                name=str(it.get("name") or f"Clip {idx + 1}"),
                tl_start=round(tl_start, 3),
                tl_end=round(tl_end, 3),
                duration_sec=dur,
                in_marked_range=bool(it.get("in_marked_range", True)),
                has_fusion_comp=bool(it.get("has_fusion_comp", False)),
                has_dynamic_zoom=bool(it.get("has_dynamic_zoom", False)),
            )
        )

    return DynamicZoomContextResponse(
        connected=True,
        project_name=str(snap.get("project_name") or ""),
        timeline_name=str(snap.get("timeline_name") or ""),
        timeline_fps=tl_fps,
        track_index=int(snap.get("track_index") or track_index),
        video_track_count=max(1, int(snap.get("video_track_count") or 1)),
        total_duration_sec=round(total_dur, 3),
        has_mark_in_out=bool(snap.get("has_mark_in_out", False)),
        mark_in_sec=(
            round(float(snap["mark_in_sec"]), 3)
            if snap.get("mark_in_sec") is not None
            else None
        ),
        mark_out_sec=(
            round(float(snap["mark_out_sec"]), 3)
            if snap.get("mark_out_sec") is not None
            else None
        ),
        clips=clips,
    )


@router.post("/apply", response_model=DynamicZoomApplyResponse)
async def apply_dynamic_zoom(
    payload: DynamicZoomApplyRequest,
) -> DynamicZoomApplyResponse:
    """Apply smooth native Fusion Transform Dynamic Zoom across the target Resolve video track."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    fps = payload.timeline_fps
    st_fps = bridge_manager.status().get("timeline_fps")
    if st_fps and float(st_fps) > 0:
        fps = float(st_fps)

    period = compute_total_cycle_sec(payload.params)
    expr = build_fusion_size_expression(
        payload.params,
        fps=fps,
        render_start_expr="__RENDER_START__",
    )
    edge_int = EDGE_MODE_TO_FUSION_INT.get(payload.params.edge_mode, 2)
    template_dir = get_project_media_dir("frame_mask", "_templates")
    base_comp_path, export_comp_path = ensure_base_fusion_comp(template_dir)

    bridge_payload = {
        "trackIndex": payload.track_index,
        "scope": payload.scope,
        "clipIndices": payload.clip_indices,
        "useMarkInOut": bool(payload.use_mark_in_out or payload.scope == "marked_range"),
        "markInSec": payload.mark_in_sec,
        "markOutSec": payload.mark_out_sec,
        "baseCompPath": str(base_comp_path),
        "exportCompPath": str(export_comp_path),
        "sizeExpression": expr,
        "pattern": payload.params.pattern,
        "easing": payload.params.easing,
        "minZoom": round(payload.params.min_zoom, 5),
        "maxZoom": round(payload.params.max_zoom, 5),
        "holdOutSec": round(payload.params.hold_out_sec, 4),
        "zoomInSec": round(payload.params.zoom_in_sec, 4),
        "holdInSec": round(payload.params.hold_in_sec, 4),
        "zoomOutSec": round(payload.params.zoom_out_sec, 4),
        "cycleSec": round(period, 4),
        "startDelaySec": round(payload.params.start_delay_sec, 4),
        "fps": round(fps, 4),
        "centerX": round(payload.params.center_x, 4),
        "centerY": round(payload.params.center_y, 4),
        "edgeMode": edge_int,
        "nodeName": "SilenceCut_DynamicZoom",
    }

    try:
        bridge_res = await bridge_manager.execute_command("apply_dynamic_zoom", bridge_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    applied = int(bridge_res.get("applied_clips") or 0)
    skipped = int(bridge_res.get("skipped_clips") or 0)
    scoped_io = bool(bridge_res.get("scoped_to_mark_in_out", False))
    range_note = " within Mark In/Out" if scoped_io else ""
    method = str(bridge_res.get("method") or "fusion")
    verified_peak = bridge_res.get("verified_peak_zoom")
    peak_note = f", verified peak {float(verified_peak):.3f}× via {method}" if verified_peak else ""
    return DynamicZoomApplyResponse(
        track_index=payload.track_index,
        applied_clips=applied,
        skipped_clips=skipped,
        scoped_to_mark_in_out=scoped_io,
        total_cycle_sec=period,
        fusion_expression=expr,
        bridge_result=bridge_res,
        message=(
            f"Applied smooth Dynamic Zoom ({payload.params.min_zoom:.2f}× → {payload.params.max_zoom:.2f}×, "
            f"{period:.1f}s cycle{peak_note}) to {applied} clip(s) on Track V{payload.track_index}{range_note} "
            f"(saved natively in Resolve project)."
        ),
    )


@router.post("/remove", response_model=DynamicZoomRemoveResponse)
async def remove_dynamic_zoom(
    payload: DynamicZoomRemoveRequest,
) -> DynamicZoomRemoveResponse:
    """Remove SilenceCut_DynamicZoom Fusion Transform node(s) from the target video track."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    template_dir = get_project_media_dir("frame_mask", "_templates")
    _, export_comp_path = ensure_base_fusion_comp(template_dir)

    bridge_payload = {
        "trackIndex": payload.track_index,
        "scope": payload.scope,
        "clipIndices": payload.clip_indices,
        "useMarkInOut": bool(payload.use_mark_in_out or payload.scope == "marked_range"),
        "markInSec": payload.mark_in_sec,
        "markOutSec": payload.mark_out_sec,
        "exportCompPath": str(export_comp_path),
        "nodeName": "SilenceCut_DynamicZoom",
    }

    try:
        bridge_res = await bridge_manager.execute_command("remove_dynamic_zoom", bridge_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    removed = int(bridge_res.get("removed_clips") or 0)
    return DynamicZoomRemoveResponse(
        track_index=payload.track_index,
        removed_clips=removed,
        bridge_result=bridge_res,
        message=(
            f"Removed Dynamic Zoom from {removed} clip(s) on Track V{payload.track_index}."
            if removed > 0
            else f"No SilenceCut Dynamic Zoom nodes found on Track V{payload.track_index}."
        ),
    )
