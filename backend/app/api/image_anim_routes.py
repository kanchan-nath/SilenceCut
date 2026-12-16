"""FastAPI routes for Tab 18: Image Animation + Auto-Synced SFX."""

from __future__ import annotations

import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.frame_mask_engine import ensure_base_fusion_comp, extract_preview_frame_jpg
from app.core.image_anim_engine import (
    IMAGE_ANIM_PRESETS,
    build_animation_keyframes,
    compute_image_anim_sfx_gain_db,
    compute_sfx_placement,
    select_matching_sfx,
)
from app.core.image_anim_schemas import (
    ImageAnimApplyRequest,
    ImageAnimApplyResponse,
    ImageAnimBatchApplyRequest,
    ImageAnimBatchApplyResponse,
    ImageAnimBatchClipResult,
    ImageAnimBatchRemoveRequest,
    ImageAnimBatchRemoveResponse,
    ImageAnimClipInfo,
    ImageAnimContextResponse,
    ImageAnimEditTransform,
    ImageAnimParams,
    ImageAnimPresetInfo,
    ImageAnimPreviewFrameRequest,
    ImageAnimPreviewFrameResponse,
    ImageAnimRemoveRequest,
    ImageAnimRemoveResponse,
    ImageAnimSfxCatalogResponse,
    ImageAnimSfxOption,
    ImageAnimUndoRequest,
    ImageAnimUndoResponse,
)
from app.core.media_storage import find_job_media_file, get_project_media_dir
from app.core.range_scope import filter_items_by_range, resolve_effective_range
from app.core.sfx_library import (
    load_sfx_catalog,
    render_leveled_sfx_clip,
)

router = APIRouter(prefix="/api/image-anim", tags=["image_anim"])

# Per-clip session undo history: key -> list of snapshots (newest last)
# Snapshot format: {"mode": "original"} | {"mode": "previous_animation", "params": ImageAnimParams}
_UNDO_STACK: dict[str, list[dict[str, Any]]] = {}
_LAST_APPLIED_PARAMS: dict[str, ImageAnimParams] = {}
_MAX_UNDO_DEPTH = 20

_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def _clip_key(timeline_name: str, track_index: int, clip_index: int, tl_start_frame: int) -> str:
    return f"{timeline_name}::V{track_index}::{clip_index}::{tl_start_frame}"


def _parse_clip_info(raw: dict[str, Any], tl_fps: float) -> ImageAnimClipInfo:
    tl_start = max(0.0, float(raw.get("tl_start") or 0.0))
    tl_end = max(tl_start, float(raw.get("tl_end") or tl_start))
    dur_sec = max(0.0, tl_end - tl_start)
    start_f = int(raw.get("tl_start_frame") or round(tl_start * tl_fps))
    end_f = int(raw.get("tl_end_frame") or round(tl_end * tl_fps))
    dur_f = max(1, int(raw.get("duration_frames") or max(1, end_f - start_f)))
    et_raw = raw.get("edit_transform") if isinstance(raw.get("edit_transform"), dict) else {}
    edit_transform = ImageAnimEditTransform(
        zoom_x=float(et_raw.get("zoom_x") if et_raw.get("zoom_x") is not None else 1.0),
        zoom_y=float(et_raw.get("zoom_y") if et_raw.get("zoom_y") is not None else 1.0),
        pan=float(et_raw.get("pan") or 0.0),
        tilt=float(et_raw.get("tilt") or 0.0),
        crop_left=float(et_raw.get("crop_left") or 0.0),
        crop_right=float(et_raw.get("crop_right") or 0.0),
        crop_top=float(et_raw.get("crop_top") or 0.0),
        crop_bottom=float(et_raw.get("crop_bottom") or 0.0),
    )
    return ImageAnimClipInfo(
        track_index=int(raw.get("track_index") or 1),
        clip_index=int(raw.get("clip_index") or 0),
        name=str(raw.get("name") or "Clip"),
        file_path=str(raw.get("file_path") or ""),
        tl_start=round(tl_start, 3),
        tl_end=round(tl_end, 3),
        tl_start_frame=start_f,
        tl_end_frame=end_f,
        duration_sec=round(dur_sec, 3),
        duration_frames=dur_f,
        is_under_playhead=bool(raw.get("is_under_playhead", False)),
        has_fusion_comp=bool(raw.get("has_fusion_comp", False)),
        has_delta_keyer=bool(raw.get("has_delta_keyer", False)),
        has_image_anim=bool(raw.get("has_image_anim", False)),
        applied_preset_id=(str(raw["applied_preset_id"]) if raw.get("applied_preset_id") else None),
        applied_sfx_tag=(str(raw["applied_sfx_tag"]) if raw.get("applied_sfx_tag") else None),
        applied_sfx_track=(int(raw["applied_sfx_track"]) if raw.get("applied_sfx_track") else None),
        edit_transform=edit_transform,
    )


async def _fetch_resolve_context() -> dict[str, Any]:
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )
    try:
        return await bridge_manager.execute_command("get_image_anim_context", {})
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _find_clip_in_snapshot(
    snap: dict[str, Any],
    track_index: int,
    clip_index: int,
) -> ImageAnimClipInfo:
    tl_fps = float(snap.get("timeline_fps") or 24.0)
    raw_clips = snap.get("clips") or []
    for raw in raw_clips:
        raw_track = int(raw["track_index"]) if raw.get("track_index") is not None else 0
        raw_clip = int(raw["clip_index"]) if raw.get("clip_index") is not None else -1
        if raw_track == track_index and raw_clip == clip_index:
            return _parse_clip_info(raw, tl_fps)
    raise HTTPException(
        status_code=404,
        detail=f"Clip index {clip_index} on Track V{track_index} was not found on the active timeline.",
    )


@router.get("/presets", response_model=list[ImageAnimPresetInfo])
async def list_image_anim_presets() -> list[ImageAnimPresetInfo]:
    """Return all 9 YouTuber-style image animation presets."""
    return IMAGE_ANIM_PRESETS


@router.get("/sfx-catalog", response_model=ImageAnimSfxCatalogResponse)
async def get_image_anim_sfx_catalog() -> ImageAnimSfxCatalogResponse:
    """Return indexed local SFX assets and auto-matched default asset IDs per animation preset."""
    catalog = load_sfx_catalog(auto_index=True)
    options = [
        ImageAnimSfxOption(
            id=asset.id,
            name=asset.name,
            category=asset.category,
            duration_ms=asset.duration_ms,
            sync_mode=asset.sync_mode,
            peak_offset_ms=asset.peak_offset_ms,
            preview_url=f"/api/image-anim/sfx-preview/{asset.id}",
        )
        for asset in catalog
    ]
    recommended: dict[str, str] = {}
    for preset in IMAGE_ANIM_PRESETS:
        matched = select_matching_sfx(preset.id, catalog)
        if matched is not None:
            recommended[preset.id] = matched.id
    return ImageAnimSfxCatalogResponse(
        total=len(options),
        assets=options,
        recommended_by_preset=recommended,
    )


@router.get("/sfx-preview/{asset_id}")
async def stream_sfx_preview(asset_id: str) -> FileResponse:
    """Stream the trimmed, silence-stripped cached WAV for in-browser preview."""
    catalog = load_sfx_catalog(auto_index=False)
    asset = next((a for a in catalog if a.id == asset_id), None)
    if asset is None:
        raise HTTPException(status_code=404, detail=f"SFX asset not found: {asset_id}")
    wav_path = Path(asset.cached_wav_path)
    if not wav_path.is_file():
        raise HTTPException(status_code=404, detail=f"Cached SFX WAV missing: {wav_path.name}")
    return FileResponse(wav_path, media_type="audio/wav")


@router.get("/context", response_model=ImageAnimContextResponse)
async def get_image_anim_context(
    use_mark_in_out: bool = Query(default=False),
    mark_in_sec: float | None = Query(default=None),
    mark_out_sec: float | None = Query(default=None),
) -> ImageAnimContextResponse:
    """Inspect active Resolve timeline, detect clip under playhead, and list all overlay clips."""
    if not bridge_manager.is_connected():
        return ImageAnimContextResponse(connected=False)

    try:
        snap = await bridge_manager.execute_command("get_image_anim_context", {})
    except BridgeUnavailableError:
        return ImageAnimContextResponse(connected=False)
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    tl_fps = float(snap.get("timeline_fps") or 24.0)
    timeline_name = str(snap.get("timeline_name") or "")
    snap_has_mark = bool(snap.get("has_mark_in_out"))
    snap_mark_in = snap.get("mark_in_sec") if snap_has_mark else None
    snap_mark_out = snap.get("mark_out_sec") if snap_has_mark else None
    try:
        r_in, r_out = resolve_effective_range(
            use_mark_in_out, mark_in_sec, mark_out_sec, snap_mark_in, snap_mark_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    clips = [_parse_clip_info(raw, tl_fps) for raw in (snap.get("clips") or [])]
    if r_in is not None and r_out is not None:
        clips = filter_items_by_range(clips, r_in, r_out, start_key="tl_start", end_key="tl_end")

    active_clip: ImageAnimClipInfo | None = None
    if isinstance(snap.get("active_clip"), dict):
        active_clip = _parse_clip_info(snap["active_clip"], tl_fps)
    else:
        # Prefer highest-track clip under playhead
        under = [c for c in clips if c.is_under_playhead]
        if under:
            active_clip = sorted(under, key=lambda c: c.track_index, reverse=True)[0]

    undo_avail = False
    if active_clip is not None:
        key = _clip_key(timeline_name, active_clip.track_index, active_clip.clip_index, active_clip.tl_start_frame)
        undo_avail = bool(_UNDO_STACK.get(key))

    return ImageAnimContextResponse(
        connected=True,
        project_name=str(snap.get("project_name") or ""),
        timeline_name=timeline_name,
        timeline_fps=tl_fps,
        timeline_start_frame=int(snap.get("timeline_start_frame") or 0),
        timeline_width=max(320, int(snap.get("timeline_width") or 1920)),
        timeline_height=max(240, int(snap.get("timeline_height") or 1080)),
        video_track_count=max(1, int(snap.get("video_track_count") or 1)),
        audio_track_count=max(1, int(snap.get("audio_track_count") or 1)),
        playhead_sec=round(max(0.0, float(snap.get("playhead_sec") or 0.0)), 3),
        playhead_frame=int(snap.get("playhead_frame") or 0),
        has_mark_in_out=snap_has_mark,
        mark_in_sec=float(snap_mark_in) if snap_mark_in is not None else None,
        mark_out_sec=float(snap_mark_out) if snap_mark_out is not None else None,
        active_clip=active_clip,
        clips=clips,
        undo_available=undo_avail,
    )


@router.post("/preview-frame", response_model=ImageAnimPreviewFrameResponse)
async def generate_image_anim_preview(
    payload: ImageAnimPreviewFrameRequest,
) -> ImageAnimPreviewFrameResponse:
    """Extract or export a still image of the selected clip for the live animated preview stage."""
    snap = await _fetch_resolve_context()
    clip = _find_clip_in_snapshot(snap, payload.track_index, payload.clip_index)
    tl_width = max(320, int(snap.get("timeline_width") or 1920))
    tl_height = max(240, int(snap.get("timeline_height") or 1080))

    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]
    work_dir = get_project_media_dir("image_anim", resolved_job_id)
    work_dir.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex[:6]

    src_path = Path(clip.file_path) if clip.file_path else None
    is_local_image = bool(src_path and src_path.is_file() and src_path.suffix.lower() in _IMAGE_EXTENSIONS)

    # Prefer direct local image if no DeltaKeyer is active (fast + preserves PNG alpha).
    # If DeltaKeyer is active or clip is video/compound, export live Resolve still first.
    if is_local_image and not clip.has_delta_keyer and src_path is not None:
        ext = src_path.suffix.lower()
        out_name = f"clip_{tag}{ext}"
        out_path = work_dir / out_name
        shutil.copy2(src_path, out_path)
        return ImageAnimPreviewFrameResponse(
            job_id=resolved_job_id,
            clip_name=clip.name,
            preview_url=f"/api/image-anim/preview/{resolved_job_id}/{out_name}",
            timeline_width=tl_width,
            timeline_height=tl_height,
        )

    sample_sec = (
        float(payload.sample_time_sec)
        if payload.sample_time_sec is not None
        else (clip.tl_start + min(clip.duration_sec * 0.5, max(0.25, clip.duration_sec * 0.4)))
    )
    out_name = f"clip_{tag}.png"
    out_path = work_dir / out_name

    exported = False
    try:
        still_res = await bridge_manager.execute_command(
            "export_image_anim_still",
            {
                "trackIndex": payload.track_index,
                "clipIndex": payload.clip_index,
                "sampleTimeSec": round(sample_sec, 4),
                "outPath": str(out_path),
            },
        )
        exported = bool(still_res.get("exported") and out_path.is_file())
    except (BridgeUnavailableError, BridgeExecutionError):
        exported = False

    if not exported and is_local_image and src_path is not None:
        ext = src_path.suffix.lower()
        out_name = f"clip_{tag}{ext}"
        out_path = work_dir / out_name
        shutil.copy2(src_path, out_path)
        exported = True
    elif not exported and src_path is not None and src_path.is_file():
        out_name = f"clip_{tag}.jpg"
        out_path = work_dir / out_name
        try:
            extract_preview_frame_jpg(src_path, 0.0, out_path)
            exported = out_path.is_file()
        except (FileNotFoundError, RuntimeError):
            exported = False

    if not exported:
        raise HTTPException(
            status_code=500,
            detail=f"Could not capture preview frame for '{clip.name}'.",
        )

    return ImageAnimPreviewFrameResponse(
        job_id=resolved_job_id,
        clip_name=clip.name,
        preview_url=f"/api/image-anim/preview/{resolved_job_id}/{out_name}",
        timeline_width=tl_width,
        timeline_height=tl_height,
    )


@router.get("/preview/{job_id}/{filename}")
async def stream_image_anim_preview(job_id: str, filename: str) -> FileResponse:
    """Stream extracted/exported clip preview image."""
    safe_name = Path(filename).name
    ext = Path(safe_name).suffix.lower()
    if ext not in _IMAGE_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported preview image format.")
    target = find_job_media_file("image_anim", job_id, safe_name)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail=f"Preview file not found: {safe_name}")
    media_type = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
    return FileResponse(target, media_type=media_type)


async def _execute_apply(
    snap: dict[str, Any],
    clip: ImageAnimClipInfo,
    params: ImageAnimParams,
    record_undo: bool = True,
    preloaded_catalog: list[Any] | None = None,
    preloaded_comp_paths: tuple[Path, Path] | None = None,
) -> ImageAnimApplyResponse:
    timeline_name = str(snap.get("timeline_name") or "")
    tl_fps = float(snap.get("timeline_fps") or 24.0)
    key = _clip_key(timeline_name, clip.track_index, clip.clip_index, clip.tl_start_frame)

    if record_undo:
        stack = _UNDO_STACK.setdefault(key, [])
        if clip.has_image_anim and key in _LAST_APPLIED_PARAMS:
            stack.append(
                {
                    "mode": "previous_animation",
                    "params": _LAST_APPLIED_PARAMS[key].model_copy(deep=True),
                }
            )
        else:
            stack.append({"mode": "original"})
        if len(stack) > _MAX_UNDO_DEPTH:
            del stack[:-_MAX_UNDO_DEPTH]

    anim_payload = build_animation_keyframes(
        params=params,
        fps=tl_fps,
        clip_duration_frames=clip.duration_frames,
        zoom_x=clip.edit_transform.zoom_x,
        zoom_y=clip.edit_transform.zoom_y,
    )

    sfx_wav_path_str = ""
    sfx_start_sec: float | None = None
    sfx_duration_ms: int | None = None
    sfx_asset_name: str | None = None
    sfx_tag: str | None = None

    if params.sfx_enabled:
        catalog = (
            preloaded_catalog
            if preloaded_catalog is not None
            else await asyncio.to_thread(load_sfx_catalog, auto_index=True)
        )
        chosen = select_matching_sfx(params.preset_id, catalog, params.sfx_asset_id)
        if chosen is not None:
            placement = compute_sfx_placement(
                clip_tl_start_sec=clip.tl_start,
                clip_duration_sec=clip.duration_sec,
                impact_offset_ms=int(anim_payload["impact_offset_ms"]),
                animation_duration_sec=float(anim_payload["effective_intro_sec"]),
                asset=chosen,
            )
            gain_db = compute_image_anim_sfx_gain_db(
                category=chosen.category,
                asset_lufs=chosen.integrated_lufs,
                asset_peak_dbfs=chosen.peak_dbfs,
                gain_offset_db=params.sfx_gain_offset_db,
            )
            sfx_tag = f"IA_{uuid.uuid4().hex[:8]}"
            sfx_dir = get_project_media_dir("image_anim", "sfx")
            out_wav = sfx_dir / f"SilenceCut_ImgAnimSFX_{sfx_tag}.wav"
            await asyncio.to_thread(
                render_leveled_sfx_clip,
                source_wav_path=chosen.cached_wav_path,
                out_wav_path=out_wav,
                category=chosen.category,
                gain_db=gain_db,
                duration_ms=placement.render_duration_ms,
            )
            sfx_wav_path_str = str(out_wav.resolve())
            sfx_start_sec = placement.sfx_start_sec
            sfx_duration_ms = placement.render_duration_ms
            sfx_asset_name = chosen.name

    if preloaded_comp_paths is not None:
        base_comp_path, export_comp_path = preloaded_comp_paths
    else:
        template_dir = get_project_media_dir("frame_mask", "_templates")
        base_comp_path, export_comp_path = await asyncio.to_thread(ensure_base_fusion_comp, template_dir)

    bridge_payload: dict[str, Any] = {
        "trackIndex": clip.track_index,
        "clipIndex": clip.clip_index,
        "fps": round(tl_fps, 4),
        "baseCompPath": str(base_comp_path),
        "exportCompPath": str(export_comp_path),
        "presetId": params.preset_id,
        "animation": anim_payload,
        "sfx": {
            "enabled": bool(sfx_wav_path_str),
            "wavPath": sfx_wav_path_str,
            "startSec": sfx_start_sec if sfx_start_sec is not None else clip.tl_start,
            "durationMs": sfx_duration_ms or 0,
            "tag": sfx_tag or "",
            "audioTrackIndex": params.audio_track_index,
        },
    }

    try:
        bridge_res = await bridge_manager.execute_command("apply_image_anim", bridge_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    _LAST_APPLIED_PARAMS[key] = params.model_copy(deep=True)
    sfx_applied = bool(bridge_res.get("sfx_placed", False))
    sfx_note = (
        f" + synced SFX '{sfx_asset_name}' on A{params.audio_track_index}"
        if sfx_applied and sfx_asset_name
        else ""
    )
    return ImageAnimApplyResponse(
        track_index=clip.track_index,
        clip_index=clip.clip_index,
        clip_name=clip.name,
        preset_id=params.preset_id,
        sfx_applied=sfx_applied,
        sfx_asset_name=sfx_asset_name if sfx_applied else None,
        sfx_start_sec=sfx_start_sec if sfx_applied else None,
        sfx_duration_ms=sfx_duration_ms if sfx_applied else None,
        sfx_tag=sfx_tag if sfx_applied else None,
        audio_track_index=params.audio_track_index if sfx_applied else None,
        undo_available=bool(_UNDO_STACK.get(key)),
        bridge_result=bridge_res,
        message=f"Applied '{params.preset_id}' to '{clip.name}' (V{clip.track_index}){sfx_note}.",
    )


@router.post("/apply", response_model=ImageAnimApplyResponse)
async def apply_image_anim(payload: ImageAnimApplyRequest) -> ImageAnimApplyResponse:
    """Apply native Fusion image animation + zero-silence synced SFX to the selected Resolve clip."""
    snap = await _fetch_resolve_context()
    clip = _find_clip_in_snapshot(snap, payload.track_index, payload.clip_index)
    return await _execute_apply(snap, clip, payload.params, record_undo=True)


@router.post("/remove", response_model=ImageAnimRemoveResponse)
async def remove_image_anim(payload: ImageAnimRemoveRequest) -> ImageAnimRemoveResponse:
    """Remove SilenceCut Image Animation Fusion nodes, restore Edit Crop, and delete linked SFX."""
    snap = await _fetch_resolve_context()
    clip = _find_clip_in_snapshot(snap, payload.track_index, payload.clip_index)
    timeline_name = str(snap.get("timeline_name") or "")
    key = _clip_key(timeline_name, clip.track_index, clip.clip_index, clip.tl_start_frame)

    if key in _LAST_APPLIED_PARAMS:
        stack = _UNDO_STACK.setdefault(key, [])
        stack.append(
            {
                "mode": "previous_animation",
                "params": _LAST_APPLIED_PARAMS[key].model_copy(deep=True),
            }
        )
        if len(stack) > _MAX_UNDO_DEPTH:
            del stack[:-_MAX_UNDO_DEPTH]

    try:
        bridge_res = await bridge_manager.execute_command(
            "remove_image_anim",
            {
                "trackIndex": payload.track_index,
                "clipIndex": payload.clip_index,
                "audioTrackIndex": payload.audio_track_index or clip.applied_sfx_track or 0,
            },
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    _LAST_APPLIED_PARAMS.pop(key, None)
    removed_nodes = int(bridge_res.get("removed_nodes") or 0)
    removed_sfx = int(bridge_res.get("removed_sfx_clips") or 0)
    restored_crop = bool(bridge_res.get("restored_crop", False))

    return ImageAnimRemoveResponse(
        track_index=payload.track_index,
        clip_index=payload.clip_index,
        removed_nodes=removed_nodes,
        removed_sfx_clips=removed_sfx,
        restored_crop=restored_crop,
        undo_available=bool(_UNDO_STACK.get(key)),
        bridge_result=bridge_res,
        message=(
            f"Removed animation ({removed_nodes} node(s)) and {removed_sfx} linked SFX clip(s) from '{clip.name}'."
            if (removed_nodes > 0 or removed_sfx > 0)
            else f"No SilenceCut Image Animation found on '{clip.name}'."
        ),
    )


@router.post("/undo", response_model=ImageAnimUndoResponse)
async def undo_image_anim(payload: ImageAnimUndoRequest) -> ImageAnimUndoResponse:
    """Undo the last Image Animation action on the selected clip (restores original or prior animation)."""
    snap = await _fetch_resolve_context()
    clip = _find_clip_in_snapshot(snap, payload.track_index, payload.clip_index)
    timeline_name = str(snap.get("timeline_name") or "")
    key = _clip_key(timeline_name, clip.track_index, clip.clip_index, clip.tl_start_frame)

    stack = _UNDO_STACK.get(key) or []
    if not stack:
        raise HTTPException(
            status_code=400,
            detail=f"No undo history available for '{clip.name}' in this session.",
        )

    entry = stack.pop()
    mode = entry.get("mode")

    if mode == "previous_animation" and isinstance(entry.get("params"), ImageAnimParams):
        prev_params: ImageAnimParams = entry["params"]
        await _execute_apply(snap, clip, prev_params, record_undo=False)
        return ImageAnimUndoResponse(
            track_index=clip.track_index,
            clip_index=clip.clip_index,
            restored_mode="previous_animation",
            restored_preset_id=prev_params.preset_id,
            undo_remaining=len(stack),
            message=f"Undid last change and restored '{prev_params.preset_id}' on '{clip.name}'.",
        )

    try:
        await bridge_manager.execute_command(
            "remove_image_anim",
            {
                "trackIndex": clip.track_index,
                "clipIndex": clip.clip_index,
                "audioTrackIndex": clip.applied_sfx_track or 0,
            },
        )
    except BridgeUnavailableError as exc:
        stack.append(entry)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        stack.append(entry)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    _LAST_APPLIED_PARAMS.pop(key, None)
    return ImageAnimUndoResponse(
        track_index=clip.track_index,
        clip_index=clip.clip_index,
        restored_mode="original",
        restored_preset_id=None,
        undo_remaining=len(stack),
        message=f"Undid animation and restored '{clip.name}' to its original static state.",
    )


@router.post("/apply-batch", response_model=ImageAnimBatchApplyResponse)
async def apply_image_anim_batch(
    payload: ImageAnimBatchApplyRequest,
) -> ImageAnimBatchApplyResponse:
    """Apply a rotating cycle of animation presets + auto-synced SFX to clips on a video track (or Mark In/Out)."""
    snap = await _fetch_resolve_context()
    tl_fps = float(snap.get("timeline_fps") or 24.0)
    snap_has_mark = bool(snap.get("has_mark_in_out"))
    snap_mark_in = snap.get("mark_in_sec") if snap_has_mark else None
    snap_mark_out = snap.get("mark_out_sec") if snap_has_mark else None
    try:
        r_in, r_out = resolve_effective_range(
            payload.use_mark_in_out, payload.mark_in_sec, payload.mark_out_sec, snap_mark_in, snap_mark_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    track_clips = [
        _parse_clip_info(raw, tl_fps)
        for raw in (snap.get("clips") or [])
        if int(raw.get("track_index") or 0) == payload.track_index
    ]
    if r_in is not None and r_out is not None:
        track_clips = filter_items_by_range(track_clips, r_in, r_out, start_key="tl_start", end_key="tl_end")
    track_clips.sort(key=lambda c: (c.tl_start_frame, c.clip_index))

    if not track_clips:
        raise HTTPException(
            status_code=404,
            detail=f"No clips found on Track V{payload.track_index}.",
        )

    preset_map = {p.id: p for p in IMAGE_ANIM_PRESETS}
    catalog = (
        await asyncio.to_thread(load_sfx_catalog, auto_index=True)
        if payload.sfx_enabled
        else []
    )
    template_dir = get_project_media_dir("frame_mask", "_templates")
    comp_paths = await asyncio.to_thread(ensure_base_fusion_comp, template_dir)

    results: list[ImageAnimBatchClipResult] = []
    sfx_applied_count = 0

    for idx, clip in enumerate(track_clips):
        preset_id = payload.preset_ids[idx % len(payload.preset_ids)]
        preset_meta = preset_map[preset_id]
        clip_params = ImageAnimParams(
            preset_id=preset_id,
            duration_sec=preset_meta.default_duration_sec,
            direction=(
                payload.direction
                if preset_meta.supports_direction
                else preset_meta.default_direction
            ),
            motion_blur=payload.motion_blur,
            exit_animation=payload.exit_animation,
            exit_duration_sec=payload.exit_duration_sec,
            sfx_enabled=payload.sfx_enabled,
            sfx_asset_id=None,
            sfx_gain_offset_db=payload.sfx_gain_offset_db,
            audio_track_index=payload.audio_track_index,
        )
        res = await _execute_apply(
            snap,
            clip,
            clip_params,
            record_undo=True,
            preloaded_catalog=catalog,
            preloaded_comp_paths=comp_paths,
        )
        if res.sfx_applied:
            sfx_applied_count += 1
        results.append(
            ImageAnimBatchClipResult(
                clip_index=clip.clip_index,
                clip_name=clip.name,
                preset_id=preset_id,
                sfx_applied=res.sfx_applied,
                sfx_asset_name=res.sfx_asset_name,
            )
        )

    sfx_summary = (
        f" with {sfx_applied_count} synced SFX clip(s) on A{payload.audio_track_index}"
        if payload.sfx_enabled
        else ""
    )
    return ImageAnimBatchApplyResponse(
        track_index=payload.track_index,
        total_clips=len(track_clips),
        applied_count=len(results),
        sfx_applied_count=sfx_applied_count,
        preset_cycle=list(payload.preset_ids),
        results=results,
        message=(
            f"Batch animated {len(results)} clip(s) on Track V{payload.track_index} "
            f"cycling {len(payload.preset_ids)} style(s){sfx_summary}."
        ),
    )


@router.post("/remove-batch", response_model=ImageAnimBatchRemoveResponse)
async def remove_image_anim_batch(
    payload: ImageAnimBatchRemoveRequest,
) -> ImageAnimBatchRemoveResponse:
    """Remove SilenceCut Image Animation + linked SFX from clips on a video track (or Mark In/Out)."""
    snap = await _fetch_resolve_context()
    tl_fps = float(snap.get("timeline_fps") or 24.0)
    timeline_name = str(snap.get("timeline_name") or "")
    snap_has_mark = bool(snap.get("has_mark_in_out"))
    snap_mark_in = snap.get("mark_in_sec") if snap_has_mark else None
    snap_mark_out = snap.get("mark_out_sec") if snap_has_mark else None
    try:
        r_in, r_out = resolve_effective_range(
            payload.use_mark_in_out, payload.mark_in_sec, payload.mark_out_sec, snap_mark_in, snap_mark_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    track_clips = [
        _parse_clip_info(raw, tl_fps)
        for raw in (snap.get("clips") or [])
        if int(raw.get("track_index") or 0) == payload.track_index
    ]
    if r_in is not None and r_out is not None:
        track_clips = filter_items_by_range(track_clips, r_in, r_out, start_key="tl_start", end_key="tl_end")
    track_clips.sort(key=lambda c: (c.tl_start_frame, c.clip_index))

    if not track_clips:
        raise HTTPException(
            status_code=404,
            detail=f"No clips found on Track V{payload.track_index}.",
        )

    removed_clips = 0
    removed_nodes = 0
    removed_sfx_clips = 0

    for clip in track_clips:
        key = _clip_key(timeline_name, clip.track_index, clip.clip_index, clip.tl_start_frame)
        if key in _LAST_APPLIED_PARAMS:
            stack = _UNDO_STACK.setdefault(key, [])
            stack.append(
                {
                    "mode": "previous_animation",
                    "params": _LAST_APPLIED_PARAMS[key].model_copy(deep=True),
                }
            )
            if len(stack) > _MAX_UNDO_DEPTH:
                del stack[:-_MAX_UNDO_DEPTH]

        try:
            bridge_res = await bridge_manager.execute_command(
                "remove_image_anim",
                {
                    "trackIndex": clip.track_index,
                    "clipIndex": clip.clip_index,
                    "audioTrackIndex": payload.audio_track_index or clip.applied_sfx_track or 0,
                },
            )
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        _LAST_APPLIED_PARAMS.pop(key, None)
        n_nodes = int(bridge_res.get("removed_nodes") or 0)
        n_sfx = int(bridge_res.get("removed_sfx_clips") or 0)
        if n_nodes > 0 or n_sfx > 0:
            removed_clips += 1
        removed_nodes += n_nodes
        removed_sfx_clips += n_sfx

    return ImageAnimBatchRemoveResponse(
        track_index=payload.track_index,
        total_clips=len(track_clips),
        removed_clips=removed_clips,
        removed_nodes=removed_nodes,
        removed_sfx_clips=removed_sfx_clips,
        message=(
            f"Removed animations from {removed_clips}/{len(track_clips)} clip(s) on Track V{payload.track_index} "
            f"({removed_nodes} node(s), {removed_sfx_clips} linked SFX clip(s))."
            if removed_clips > 0
            else f"No SilenceCut Image Animations found on Track V{payload.track_index}."
        ),
    )
