"""FastAPI routes for Track Split & Compound (V2 -> V3 Duplicate + Native Compound/Fusion Clips)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.compound_split_engine import (
    compute_compound_split_plan,
    load_compound_split_settings,
    save_compound_split_settings,
)
from app.core.compound_split_schemas import (
    CompoundClipEntry,
    CompoundSplitApplyRequest,
    CompoundSplitApplyResponse,
    CompoundSplitContextResponse,
    CompoundSplitRemoveRequest,
    CompoundSplitRemoveResponse,
    CompoundSplitSettings,
    CompoundSplitSettingsUpdate,
    CompoundTrackSummary,
)

router = APIRouter(prefix="/api/compound-split", tags=["compound_split"])


@router.get("/settings", response_model=CompoundSplitSettings)
async def get_compound_split_settings() -> CompoundSplitSettings:
    return load_compound_split_settings()


@router.put("/settings", response_model=CompoundSplitSettings)
async def update_compound_split_settings(
    payload: CompoundSplitSettingsUpdate,
) -> CompoundSplitSettings:
    cur = load_compound_split_settings()
    updated = CompoundSplitSettings(
        source_track=payload.source_track if payload.source_track is not None else cur.source_track,
        target_track=payload.target_track if payload.target_track is not None else cur.target_track,
        source_name=payload.source_name if payload.source_name is not None else cur.source_name,
        target_name=payload.target_name if payload.target_name is not None else cur.target_name,
        clip_type=payload.clip_type if payload.clip_type is not None else cur.clip_type,
        duplicate_to_target=(
            payload.duplicate_to_target
            if payload.duplicate_to_target is not None
            else cur.duplicate_to_target
        ),
        wrap_source=payload.wrap_source if payload.wrap_source is not None else cur.wrap_source,
        wrap_target=payload.wrap_target if payload.wrap_target is not None else cur.wrap_target,
        append_timeline_prefix=(
            payload.append_timeline_prefix
            if payload.append_timeline_prefix is not None
            else cur.append_timeline_prefix
        ),
        dual_stream_split_mode=(
            payload.dual_stream_split_mode
            if payload.dual_stream_split_mode is not None
            else cur.dual_stream_split_mode
        ),
    )
    return save_compound_split_settings(updated)


@router.get("/context", response_model=CompoundSplitContextResponse)
async def get_compound_split_context() -> CompoundSplitContextResponse:
    """Inspect active timeline tracks, all Compound/Fusion clips, and compute live Split & Compound plan."""
    settings = load_compound_split_settings()
    if not bridge_manager.is_connected():
        return CompoundSplitContextResponse(connected=False, settings=settings)

    try:
        snap = await bridge_manager.execute_command("get_compound_split_context", {})
    except BridgeUnavailableError:
        return CompoundSplitContextResponse(connected=False, settings=settings)
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    tracks: list[CompoundTrackSummary] = []
    for raw_t in snap.get("tracks") or []:
        if not isinstance(raw_t, dict):
            continue
        t_idx = int(raw_t.get("track_index") or 1)
        if t_idx < 1:
            continue
        tracks.append(
            CompoundTrackSummary(
                track_index=t_idx,
                clip_count=max(0, int(raw_t.get("clip_count") or 0)),
                clip_names=[str(n) for n in (raw_t.get("clip_names") or []) if n],
                is_locked=bool(raw_t.get("is_locked", False)),
                has_compound_clip=bool(raw_t.get("has_compound_clip", False)),
                has_fusion_clip=bool(raw_t.get("has_fusion_clip", False)),
                ultrawide_clip_count=max(0, int(raw_t.get("ultrawide_clip_count") or 0)),
                has_legacy_compound=bool(raw_t.get("has_legacy_compound", False)),
            )
        )

    compound_clips: list[CompoundClipEntry] = []
    for raw_c in snap.get("compound_clips") or []:
        if not isinstance(raw_c, dict):
            continue
        compound_clips.append(
            CompoundClipEntry(
                media_id=str(raw_c.get("media_id") or ""),
                name=str(raw_c.get("name") or "Compound Clip"),
                clip_type=str(raw_c.get("clip_type") or "Compound"),
                location=str(raw_c.get("location") or "media_pool"),
                bin_path=str(raw_c.get("bin_path") or "Master"),
                track_index=(
                    int(raw_c["track_index"]) if raw_c.get("track_index") is not None else None
                ),
                duration_sec=round(max(0.0, float(raw_c.get("duration_sec") or 0.0)), 3),
                fps=round(float(raw_c.get("fps") or 24.0), 3),
                width=max(0, int(raw_c.get("width") or 0)),
                height=max(0, int(raw_c.get("height") or 0)),
                is_lossless_split=bool(raw_c.get("is_lossless_split", False)),
            )
        )

    timeline_name = str(snap.get("timeline_name") or "")
    existing_pool_names = [c.name for c in compound_clips]
    plan = compute_compound_split_plan(
        tracks,
        settings=settings,
        timeline_name=timeline_name,
        existing_pool_names=existing_pool_names,
    )

    return CompoundSplitContextResponse(
        connected=True,
        project_name=str(snap.get("project_name") or ""),
        timeline_name=timeline_name,
        timeline_fps=float(snap.get("timeline_fps") or 24.0),
        timeline_width=max(320, int(snap.get("timeline_width") or 1920)),
        timeline_height=max(240, int(snap.get("timeline_height") or 1080)),
        video_track_count=max(1, int(snap.get("video_track_count") or len(tracks) or 1)),
        tracks=tracks,
        compound_clips=compound_clips,
        settings=settings,
        plan=plan,
    )


@router.post("/apply", response_model=CompoundSplitApplyResponse)
async def apply_compound_split(
    payload: CompoundSplitApplyRequest,
) -> CompoundSplitApplyResponse:
    """Duplicate source track -> target track (video only) and wrap each into native Compound/Fusion clips."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    if payload.duplicate_to_target and payload.source_track == payload.target_track:
        raise HTTPException(
            status_code=400,
            detail="Source track and Target duplicate track must be different (e.g. V2 -> V3).",
        )

    src_name = (payload.source_name or "macOS_screen").strip() or "macOS_screen"
    dst_name = (payload.target_name or "facecam").strip() or "facecam"

    bridge_payload = {
        "sourceTrack": payload.source_track,
        "targetTrack": payload.target_track,
        "sourceName": src_name,
        "targetName": dst_name,
        "clipType": payload.clip_type,
        "duplicateToTarget": bool(payload.duplicate_to_target),
        "wrapSource": bool(payload.wrap_source),
        "wrapTarget": bool(payload.wrap_target),
        "appendTimelinePrefix": bool(payload.append_timeline_prefix),
        "skipIfAlreadyCompound": bool(payload.skip_if_already_compound),
        "dualStreamSplitMode": payload.dual_stream_split_mode,
        "videoOnly": True,
    }

    try:
        res = await bridge_manager.execute_command("apply_compound_split", bridge_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if payload.save_as_default:
        save_compound_split_settings(
            CompoundSplitSettings(
                source_track=payload.source_track,
                target_track=payload.target_track,
                source_name=src_name,
                target_name=dst_name,
                clip_type=payload.clip_type,
                duplicate_to_target=payload.duplicate_to_target,
                wrap_source=payload.wrap_source,
                wrap_target=payload.wrap_target,
                append_timeline_prefix=payload.append_timeline_prefix,
                dual_stream_split_mode=payload.dual_stream_split_mode,
            )
        )

    dup_count = int(res.get("duplicated_clips") or 0)
    src_wrapped = bool(res.get("source_wrapped", False))
    dst_wrapped = bool(res.get("target_wrapped", False))
    preframed_src = int(res.get("preframed_source_clips") or 0)
    preframed_dst = int(res.get("preframed_target_clips") or 0)
    final_src_name = str(res.get("source_compound_name") or src_name)
    final_dst_name = str(res.get("target_compound_name") or dst_name)
    skipped = bool(res.get("skipped_existing", False))
    kind_label = "Fusion Clip" if payload.clip_type == "fusion" else "Compound Clip"

    parts: list[str] = []
    if dup_count > 0:
        parts.append(
            f"Duplicated {dup_count} clip(s) V{payload.source_track}→V{payload.target_track} (video only)"
        )
    if preframed_src > 0 or preframed_dst > 0:
        parts.append("1:1 native-cropped ultrawide dual-stream clips (zero pixel loss)")
    if src_wrapped:
        parts.append(f"created {kind_label} '{final_src_name}' on V{payload.source_track}")
    if dst_wrapped:
        parts.append(f"created {kind_label} '{final_dst_name}' on V{payload.target_track}")
    if not parts:
        msg = (
            f"Tracks V{payload.source_track} and V{payload.target_track} were already wrapped — skipped double-nesting."
            if skipped
            else "No changes applied."
        )
    else:
        msg = ", ".join(parts) + " (saved in Resolve)."

    return CompoundSplitApplyResponse(
        duplicated_clips=dup_count,
        source_wrapped=src_wrapped,
        target_wrapped=dst_wrapped,
        source_compound_name=final_src_name,
        target_compound_name=final_dst_name,
        clip_type=payload.clip_type,
        skipped_existing=skipped,
        preframed_source_clips=preframed_src,
        preframed_target_clips=preframed_dst,
        bridge_result=res,
        message=msg,
    )


@router.post("/remove", response_model=CompoundSplitRemoveResponse)
async def remove_compound_split(
    payload: CompoundSplitRemoveRequest,
) -> CompoundSplitRemoveResponse:
    """Remove the duplicated Compound/Fusion clip on the target track (e.g. V3 facecam)."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    try:
        res = await bridge_manager.execute_command(
            "remove_compound_split",
            {
                "targetTrack": payload.target_track,
                "targetName": (payload.target_name or "").strip(),
            },
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    removed = int(res.get("removed_clips") or 0)
    msg = (
        f"Removed {removed} clip(s) from Track V{payload.target_track} (use Resolve Cmd+Z or Decompose in Place if you also want to unwrap V2)."
        if removed > 0
        else f"No matching clips found on Track V{payload.target_track}."
    )
    return CompoundSplitRemoveResponse(
        removed_clips=removed,
        target_track=payload.target_track,
        bridge_result=res,
        message=msg,
    )
