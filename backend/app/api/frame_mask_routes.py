"""FastAPI routes for Tab 12: Frame & Mask (Rounded Corners, Circular Facecam & PiP)."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.frame_mask_engine import (
    FRAME_MASK_PRESETS,
    compute_fusion_mask_payload,
    ensure_base_fusion_comp,
    extract_preview_frame_jpg,
    is_readable_local_file,
    is_still_image_path,
    load_applied_frame_mask_state,
    remove_applied_frame_mask_records,
    save_applied_frame_mask_records,
    strip_timeline_letterbox_jpg,
)
from app.core.frame_mask_schemas import (
    FrameMaskApplyRequest,
    FrameMaskApplyResponse,
    FrameMaskClipInfo,
    FrameMaskContextResponse,
    FrameMaskPresetInfo,
    FrameMaskPreviewRequest,
    FrameMaskPreviewResponse,
    FrameMaskRemoveRequest,
    FrameMaskRemoveResponse,
)
from app.core.media_storage import find_job_media_file, get_project_media_dir

router = APIRouter(prefix="/api/frame-mask", tags=["frame_mask"])


def _find_matching_vault_record(
    saved_records: list[dict],
    clip_index: int,
    name: str,
    tl_start: float,
    tl_end: float,
) -> dict | None:
    """Match a timeline clip to a persisted vault record by clip_index or timeline span + name."""
    for rec in saved_records:
        if int(rec.get("clip_index", -999)) == clip_index and clip_index >= 0:
            if not rec.get("name") or rec.get("name") == name:
                return rec
    for rec in saved_records:
        if (
            abs(float(rec.get("tl_start") or 0.0) - tl_start) < 0.15
            and abs(float(rec.get("tl_end") or 0.0) - tl_end) < 0.15
            and (not rec.get("name") or rec.get("name") == name)
        ):
            return rec
    return None


@router.get("/presets", response_model=list[FrameMaskPresetInfo])
async def list_frame_mask_presets() -> list[FrameMaskPresetInfo]:
    """Return built-in Frame & Mask presets (Circular Facecam, macOS 13\" Screen, Ellipse, etc.)."""
    return FRAME_MASK_PRESETS


@router.get("/context", response_model=FrameMaskContextResponse)
async def get_frame_mask_context(
    track_index: int = Query(default=2, ge=1, le=16),
    bg_track_index: int = Query(default=1, ge=0, le=16),
) -> FrameMaskContextResponse:
    """Inspect Resolve video track clips, Mark In/Out range, timeline resolution, and auto-restore dropped comps."""
    if not bridge_manager.is_connected():
        return FrameMaskContextResponse(
            connected=False,
            track_index=track_index,
            bg_track_index=bg_track_index,
        )

    try:
        snap = await bridge_manager.execute_command(
            "get_frame_mask_context",
            {"track_index": track_index, "bg_track_index": bg_track_index},
        )
    except BridgeUnavailableError:
        return FrameMaskContextResponse(
            connected=False,
            track_index=track_index,
            bg_track_index=bg_track_index,
        )
    except BridgeExecutionError as exc:
        if "Unsupported bridge action: get_frame_mask_context" in str(exc):
            try:
                snap = await bridge_manager.execute_command(
                    "get_facecam_context",
                    {"track_index": track_index},
                )
            except (BridgeUnavailableError, BridgeExecutionError) as fb_exc:
                raise HTTPException(status_code=502, detail=str(fb_exc)) from fb_exc
        else:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    # Bug 3 Layer-2 Safety Net: auto-restore any persisted Frame & Mask clip that Resolve dropped on close/shutdown
    auto_restored = 0
    tl_name = str(snap.get("timeline_name") or "").strip()
    if tl_name:
        vault_dir = get_project_media_dir("frame_mask", "_vault")
        vault_state = load_applied_frame_mask_state(vault_dir)
        saved_records = (
            ((vault_state.get("timelines") or {}).get(tl_name) or {})
            .get("tracks", {})
            .get(str(track_index), [])
        )
        if saved_records:
            raw_items_check = snap.get("items") or []
            for idx, it in enumerate(raw_items_check):
                if bool(it.get("has_frame_mask", False)):
                    continue
                c_idx = int(it.get("clip_index", idx))
                c_name = str(it.get("name") or f"Clip {idx + 1}")
                c_start = max(0.0, float(it.get("tl_start") or 0.0))
                c_end = max(c_start, float(it.get("tl_end") or c_start))
                matched = _find_matching_vault_record(saved_records, c_idx, c_name, c_start, c_end)
                if not matched:
                    continue
                comp_path = str(matched.get("comp_path") or "")
                if comp_path and Path(comp_path).is_file():
                    try:
                        res_restore = await bridge_manager.execute_command(
                            "restore_frame_mask_comp",
                            {
                                "trackIndex": track_index,
                                "clipIndex": c_idx,
                                "compPath": comp_path,
                            },
                        )
                        if int(res_restore.get("restored_clips") or 0) > 0:
                            auto_restored += int(res_restore.get("restored_clips") or 1)
                    except (BridgeUnavailableError, BridgeExecutionError):
                        pass

            if auto_restored > 0:
                try:
                    snap = await bridge_manager.execute_command(
                        "get_frame_mask_context",
                        {"track_index": track_index, "bg_track_index": bg_track_index},
                    )
                except (BridgeUnavailableError, BridgeExecutionError):
                    pass

    tl_fps = float(snap.get("timeline_fps") or 24.0)
    raw_items = snap.get("items") or []
    clips: list[FrameMaskClipInfo] = []
    for idx, it in enumerate(raw_items):
        tl_start = max(0.0, float(it.get("tl_start") or 0.0))
        tl_end = max(tl_start, float(it.get("tl_end") or tl_start))
        fp_str = str(it.get("file_path") or "")
        c_name = str(it.get("name") or f"Clip {idx + 1}")
        clips.append(
            FrameMaskClipInfo(
                clip_index=int(it.get("clip_index", idx)),
                name=c_name,
                file_path=fp_str,
                tl_start=round(tl_start, 3),
                tl_end=round(tl_end, 3),
                duration_sec=round(max(0.0, tl_end - tl_start), 3),
                src_start_frame=float(it.get("src_start_frame") or 0.0),
                src_end_frame=float(it.get("src_end_frame") or 0.0),
                clip_fps=float(it.get("clip_fps") or tl_fps),
                source_width=(int(it["source_width"]) if it.get("source_width") else None),
                source_height=(int(it["source_height"]) if it.get("source_height") else None),
                in_marked_range=bool(it.get("in_marked_range", True)),
                has_fusion_comp=bool(it.get("has_fusion_comp", False)),
                has_frame_mask=bool(it.get("has_frame_mask", False)),
                is_image=bool(it.get("is_image", False)) or is_still_image_path(fp_str) or is_still_image_path(c_name),
            )
        )

    bg_info = snap.get("bg_clip") if isinstance(snap.get("bg_clip"), dict) else None
    return FrameMaskContextResponse(
        connected=True,
        project_name=str(snap.get("project_name") or ""),
        timeline_name=str(snap.get("timeline_name") or ""),
        timeline_fps=tl_fps,
        timeline_start_frame=int(snap.get("timeline_start_frame") or 0),
        timeline_width=max(320, int(snap.get("timeline_width") or 1920)),
        timeline_height=max(240, int(snap.get("timeline_height") or 1080)),
        track_index=int(snap.get("track_index") or track_index),
        bg_track_index=int(snap.get("bg_track_index") or bg_track_index),
        video_track_count=max(1, int(snap.get("video_track_count") or 1)),
        playhead_sec=round(max(0.0, float(snap.get("playhead_sec") or 0.0)), 3),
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
        bg_clip_name=str(bg_info.get("name")) if bg_info and bg_info.get("name") else None,
        bg_clip_file_path=str(bg_info.get("file_path")) if bg_info and bg_info.get("file_path") else None,
        auto_restored_clips=auto_restored,
    )


@router.post("/preview-frame", response_model=FrameMaskPreviewResponse)
async def generate_frame_mask_preview(
    payload: FrameMaskPreviewRequest,
) -> FrameMaskPreviewResponse:
    """Extract live foreground clip frame + optional background track frame for interactive composite preview."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    try:
        snap = await bridge_manager.execute_command(
            "get_frame_mask_context",
            {
                "track_index": payload.track_index,
                "bg_track_index": payload.bg_track_index if payload.include_background else 0,
            },
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    tl_fps = float(snap.get("timeline_fps") or 24.0)
    tl_width = max(320, int(snap.get("timeline_width") or 1920))
    tl_height = max(240, int(snap.get("timeline_height") or 1080))
    raw_items = snap.get("items") or []
    if not raw_items:
        raise HTTPException(
            status_code=404,
            detail=f"No video clips found on Track V{payload.track_index}.",
        )

    has_mark = bool(snap.get("has_mark_in_out", False))
    mark_in = float(snap["mark_in_sec"]) if snap.get("mark_in_sec") is not None else None
    mark_out = float(snap["mark_out_sec"]) if snap.get("mark_out_sec") is not None else None
    playhead = float(snap.get("playhead_sec") or 0.0)

    # Pick foreground clip strictly by user intent (NEVER skip Compound Clips and leak an unrelated clip!)
    # Priority: explicit clip_index > clip in Mark In/Out > clip under playhead > first clip on track
    fg_item = None
    if payload.clip_index is not None:
        fg_item = next(
            (it for it in raw_items if int(it.get("clip_index", -1)) == payload.clip_index),
            None,
        )
    if fg_item is None and payload.use_mark_in_out and has_mark:
        fg_item = next(
            (it for it in raw_items if it.get("in_marked_range")),
            None,
        )
    if fg_item is None:
        fg_item = next(
            (
                it
                for it in raw_items
                if float(it.get("tl_start") or 0.0) <= playhead <= float(it.get("tl_end") or 0.0)
            ),
            None,
        )
    if fg_item is None:
        fg_item = raw_items[0]

    fg_tl_start = float(fg_item.get("tl_start") or 0.0)
    fg_tl_end = max(fg_tl_start + 0.1, float(fg_item.get("tl_end") or fg_tl_start + 0.1))

    # Choose timeline sample timestamp inside the selected foreground clip
    if payload.sample_time_sec is not None:
        sample_tl_sec = max(fg_tl_start, min(fg_tl_end, float(payload.sample_time_sec)))
    elif payload.use_mark_in_out and has_mark and mark_in is not None and mark_out is not None and mark_out > mark_in:
        ov_s = max(fg_tl_start, mark_in)
        ov_e = min(fg_tl_end, mark_out)
        sample_tl_sec = (ov_s + ov_e) * 0.5 if ov_e > ov_s else (fg_tl_start + fg_tl_end) * 0.5
    elif fg_tl_start <= playhead <= fg_tl_end:
        sample_tl_sec = playhead
    else:
        sample_tl_sec = (fg_tl_start + fg_tl_end) * 0.5

    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]
    work_dir = get_project_media_dir("frame_mask", resolved_job_id)
    work_dir.mkdir(parents=True, exist_ok=True)
    cache_bust = int(time.time() * 1000)
    tag = uuid.uuid4().hex[:6]
    fg_name = f"fg_{tag}.jpg"
    fg_out_path = work_dir / fg_name

    fg_file_path_str = str(fg_item.get("file_path") or "").strip()
    fg_has_local_file = bool(fg_file_path_str and is_readable_local_file(Path(fg_file_path_str)))

    bg_info = snap.get("bg_clip") if isinstance(snap.get("bg_clip"), dict) else None
    want_bg = bool(
        payload.include_background
        and payload.bg_track_index > 0
        and payload.bg_track_index != payload.track_index
        and bg_info is not None
    )
    bg_file_path_str = str(bg_info.get("file_path") or "").strip() if bg_info else ""
    bg_has_local_file = bool(want_bg and bg_file_path_str and is_readable_local_file(Path(bg_file_path_str)))

    bg_name = f"bg_{tag}.jpg"
    bg_out_path = work_dir / bg_name
    bg_preview_url: str | None = None
    bg_clip_name: str | None = None

    # Try fast local FFmpeg/sips extraction first when the file is readable by this process;
    # automatically fall back to Resolve's native ExportCurrentFrameAsStill for Compound Clips,
    # macOS TCC-sandboxed screenshots (NSIRD_screencaptureui_*), or any unreadable/unsupported file.
    need_resolve_fg = not fg_has_local_file
    need_resolve_bg = want_bg and not bg_has_local_file

    if fg_has_local_file:
        fg_fps = float(fg_item.get("clip_fps") or tl_fps)
        if fg_fps <= 0:
            fg_fps = tl_fps
        fg_src_base = max(0.0, float(fg_item.get("src_start_frame") or 0.0) / fg_fps)
        fg_src_sec = fg_src_base + max(0.0, sample_tl_sec - fg_tl_start)
        try:
            extract_preview_frame_jpg(Path(fg_file_path_str), fg_src_sec, fg_out_path)
        except (OSError, PermissionError, RuntimeError):
            need_resolve_fg = True

    if bg_has_local_file and bg_info is not None:
        bg_tl_start = float(bg_info.get("tl_start") or 0.0)
        bg_fps = float(bg_info.get("clip_fps") or tl_fps)
        if bg_fps <= 0:
            bg_fps = tl_fps
        bg_src_base = max(0.0, float(bg_info.get("src_start_frame") or 0.0) / bg_fps)
        bg_src_sec = bg_src_base + max(0.0, sample_tl_sec - bg_tl_start)
        try:
            extract_preview_frame_jpg(Path(bg_file_path_str), bg_src_sec, bg_out_path)
            bg_preview_url = f"/api/frame-mask/preview/{resolved_job_id}/{bg_name}?v={cache_bust}"
            bg_clip_name = str(bg_info.get("name") or "")
        except (OSError, PermissionError, RuntimeError):
            need_resolve_bg = True

    if need_resolve_fg or need_resolve_bg:
        try:
            still_res = await bridge_manager.execute_command(
                "export_frame_mask_stills",
                {
                    "trackIndex": payload.track_index,
                    "bgTrackIndex": payload.bg_track_index if need_resolve_bg else 0,
                    "sampleTimeSec": round(sample_tl_sec, 4),
                    "fgPath": str(fg_out_path) if need_resolve_fg else "",
                    "bgPath": str(bg_out_path) if need_resolve_bg else "",
                },
            )
        except (BridgeUnavailableError, BridgeExecutionError) as exc:
            if need_resolve_fg:
                raise HTTPException(
                    status_code=502,
                    detail=(
                        f"Could not read '{fg_item.get('name', 'Clip')}' directly (macOS screenshot sandbox or Compound Clip) "
                        f"and Resolve still export failed: {exc}"
                    ),
                ) from exc
            still_res = {}

        if need_resolve_fg and not (still_res.get("fg_exported") and fg_out_path.is_file()):
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Could not export live frame for '{fg_item.get('name', 'Clip')}' "
                    f"from DaVinci Resolve. Re-run Workspace → Scripts → SilenceCut after updating the bridge."
                ),
            )
        if need_resolve_bg and still_res.get("bg_exported") and bg_out_path.is_file():
            bg_preview_url = f"/api/frame-mask/preview/{resolved_job_id}/{bg_name}?v={cache_bust}"
            bg_clip_name = str(bg_info.get("name") or "") if bg_info else None

    fg_src_w = int(fg_item["source_width"]) if fg_item.get("source_width") else None
    fg_src_h = int(fg_item["source_height"]) if fg_item.get("source_height") else None
    if need_resolve_fg and fg_src_w and fg_src_h and fg_out_path.is_file():
        # Strip synthetic pillarbox/letterbox bars added by Resolve ExportCurrentFrameAsStill
        # so the SilenceCut preview matches Fusion MediaIn1 1:1 (e.g. 2940x1912 macOS screenshots).
        strip_timeline_letterbox_jpg(fg_out_path, fg_src_w, fg_src_h, tl_width, tl_height)
    # Compound/Fusion clips exported via Resolve ExportCurrentFrameAsStill always render at timeline resolution
    if need_resolve_fg and (fg_src_w is None or fg_src_h is None):
        fg_src_w = tl_width
        fg_src_h = tl_height

    return FrameMaskPreviewResponse(
        job_id=resolved_job_id,
        timeline_width=tl_width,
        timeline_height=tl_height,
        sample_time_sec=round(sample_tl_sec, 3),
        fg_clip_name=str(fg_item.get("name") or "Clip"),
        fg_source_width=fg_src_w,
        fg_source_height=fg_src_h,
        bg_clip_name=bg_clip_name,
        fg_preview_url=f"/api/frame-mask/preview/{resolved_job_id}/{fg_name}?v={cache_bust}",
        bg_preview_url=bg_preview_url,
    )


@router.get("/preview/{job_id}/{filename}")
async def stream_frame_mask_preview(job_id: str, filename: str) -> FileResponse:
    """Stream extracted foreground/background JPEG preview frames with strict no-cache headers."""
    safe_name = Path(filename).name
    if not safe_name.endswith(".jpg"):
        raise HTTPException(status_code=400, detail="Only .jpg preview frames are served here.")
    target = find_job_media_file("frame_mask", job_id, safe_name)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail=f"Preview frame not found: {safe_name}")
    return FileResponse(
        target,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@router.post("/apply", response_model=FrameMaskApplyResponse)
async def apply_frame_mask(payload: FrameMaskApplyRequest) -> FrameMaskApplyResponse:
    """Apply native Fusion Frame & Mask and persist .comp backups so effects survive app close & shutdown."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    fps = payload.timeline_fps
    st_fps = bridge_manager.status().get("timeline_fps")
    if st_fps and float(st_fps) > 0:
        fps = float(st_fps)

    fusion_cfg = compute_fusion_mask_payload(
        payload.params,
        timeline_width=payload.timeline_width,
        timeline_height=payload.timeline_height,
    )

    template_dir = get_project_media_dir("frame_mask", "_templates")
    base_comp_path, export_comp_path = ensure_base_fusion_comp(template_dir)
    vault_dir = get_project_media_dir("frame_mask", "_vault")
    persist_comp_dir = vault_dir / "comps"
    persist_comp_dir.mkdir(parents=True, exist_ok=True)

    bridge_payload = {
        "trackIndex": payload.track_index,
        "scope": payload.scope,
        "clipIndices": payload.clip_indices,
        "useMarkInOut": bool(payload.use_mark_in_out and payload.scope == "marked_range"),
        "markInSec": payload.mark_in_sec,
        "markOutSec": payload.mark_out_sec,
        "fps": round(fps, 4),
        "baseCompPath": str(base_comp_path),
        "exportCompPath": str(export_comp_path),
        "persistCompDir": str(persist_comp_dir),
        **fusion_cfg,
    }

    try:
        bridge_res = await bridge_manager.execute_command("apply_frame_mask", bridge_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    applied = int(bridge_res.get("applied_clips") or 0)
    skipped = int(bridge_res.get("skipped_clips") or 0)
    scoped_io = bool(bridge_res.get("scoped_to_mark_in_out", False))
    project_saved = bridge_res.get("project_saved")

    # Persist applied clip metadata + .comp backup paths to vault
    applied_items = bridge_res.get("applied_items")
    tl_name = str(bridge_res.get("timeline_name") or "").strip()
    if applied > 0 and isinstance(applied_items, list) and applied_items:
        records = [
            {
                "clip_index": item.get("clip_index", -1),
                "name": item.get("name", ""),
                "tl_start": item.get("tl_start", 0.0),
                "tl_end": item.get("tl_end", 0.0),
                "comp_path": item.get("comp_path", ""),
                "fusion_cfg": fusion_cfg,
            }
            for item in applied_items
            if isinstance(item, dict)
        ]
        if records:
            save_applied_frame_mask_records(
                vault_dir,
                timeline_name=tl_name or "default",
                track_index=payload.track_index,
                records=records,
            )

    range_note = " within Mark In/Out" if scoped_io else ""
    crop_note = " + Source Crop" if fusion_cfg.get("sourceCropEnabled") else ""
    return FrameMaskApplyResponse(
        track_index=payload.track_index,
        applied_clips=applied,
        skipped_clips=skipped,
        scoped_to_mark_in_out=scoped_io,
        project_saved=(bool(project_saved) if project_saved is not None else None),
        bridge_result=bridge_res,
        message=(
            f"Applied Frame & Mask{crop_note} ({payload.params.shape_type}, radius {payload.params.corner_radius_pct:.0f}%) "
            f"to {applied} clip(s) on Track V{payload.track_index}{range_note} natively in Fusion (saved persistently)."
        ),
    )


@router.post("/remove", response_model=FrameMaskRemoveResponse)
async def remove_frame_mask(payload: FrameMaskRemoveRequest) -> FrameMaskRemoveResponse:
    """Remove all SilenceCut Frame & Mask Fusion nodes and clear their persistent vault records."""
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
    }
    try:
        bridge_res = await bridge_manager.execute_command("remove_frame_mask", bridge_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    removed = int(bridge_res.get("removed_clips") or 0)
    project_saved = bridge_res.get("project_saved")
    tl_name = str(bridge_res.get("timeline_name") or "").strip()
    removed_indices = bridge_res.get("removed_clip_indices")
    vault_dir = get_project_media_dir("frame_mask", "_vault")
    if isinstance(removed_indices, list) and removed_indices:
        remove_applied_frame_mask_records(
            vault_dir,
            timeline_name=tl_name or "default",
            track_index=payload.track_index,
            clip_indices=[int(i) for i in removed_indices],
        )
    elif payload.scope == "entire_track":
        remove_applied_frame_mask_records(
            vault_dir,
            timeline_name=tl_name or "default",
            track_index=payload.track_index,
            remove_all_on_track=True,
        )

    return FrameMaskRemoveResponse(
        track_index=payload.track_index,
        removed_clips=removed,
        project_saved=(bool(project_saved) if project_saved is not None else None),
        bridge_result=bridge_res,
        message=(
            f"Removed Frame & Mask from {removed} clip(s) on Track V{payload.track_index}."
            if removed > 0
            else f"No SilenceCut Frame & Mask nodes found on Track V{payload.track_index}."
        ),
    )
