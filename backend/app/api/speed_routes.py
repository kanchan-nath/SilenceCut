"""FastAPI routes for Speed / Pacing (Native DaVinci Resolve OTIO LinearTimeWarp)."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.media_storage import get_project_media_dir
from app.core.speed_engine import compute_speed_preview, patch_otio_timeline
from app.core.speed_schemas import (
    SpeedApplyRequest,
    SpeedApplyResponse,
    SpeedClipInfo,
    SpeedContextResponse,
    SpeedPreviewRequest,
    SpeedPreviewResponse,
)

router = APIRouter(prefix="/api/speed", tags=["speed"])


def _sanitize_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")
    return cleaned or "Timeline"


@router.get("/context", response_model=SpeedContextResponse)
async def get_speed_context(
    video_track_index: int = Query(default=1, ge=1, le=16),
    audio_track_index: int = Query(default=1, ge=1, le=16),
) -> SpeedContextResponse:
    """Inspect active Resolve timeline clips (V1 + A1) and live Mark In / Mark Out range."""
    if not bridge_manager.is_connected():
        return SpeedContextResponse(
            connected=False,
            video_track_index=video_track_index,
            audio_track_index=audio_track_index,
        )

    try:
        snap = await bridge_manager.execute_command(
            "get_speed_context",
            {
                "video_track_index": video_track_index,
                "audio_track_index": audio_track_index,
            },
        )
    except BridgeUnavailableError:
        return SpeedContextResponse(
            connected=False,
            video_track_index=video_track_index,
            audio_track_index=audio_track_index,
        )
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    tl_fps = float(snap.get("timeline_fps") or 24.0)
    raw_items = snap.get("video_items") or []
    clips: list[SpeedClipInfo] = []
    max_end = 0.0
    for idx, it in enumerate(raw_items):
        tl_start = max(0.0, float(it.get("tl_start") or 0.0))
        tl_end = max(tl_start, float(it.get("tl_end") or tl_start))
        if tl_end > max_end:
            max_end = tl_end
        clips.append(
            SpeedClipInfo(
                clip_index=int(it.get("clip_index", idx)),
                name=str(it.get("name") or f"Clip {idx + 1}"),
                tl_start=round(tl_start, 3),
                tl_end=round(tl_end, 3),
                duration_sec=round(max(0.0, tl_end - tl_start), 3),
                in_marked_range=bool(it.get("in_marked_range", True)),
            )
        )

    return SpeedContextResponse(
        connected=True,
        project_name=str(snap.get("project_name") or ""),
        timeline_name=str(snap.get("timeline_name") or ""),
        timeline_fps=tl_fps,
        video_track_index=int(snap.get("video_track_index") or video_track_index),
        audio_track_index=int(snap.get("audio_track_index") or audio_track_index),
        video_track_count=max(1, int(snap.get("video_track_count") or 1)),
        audio_track_count=max(1, int(snap.get("audio_track_count") or 1)),
        total_duration_sec=round(max_end, 3),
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
        video_clips=clips,
        audio_clip_count=int(snap.get("audio_clip_count") or 0),
    )


@router.post("/preview", response_model=SpeedPreviewResponse)
async def preview_speed_change(
    payload: SpeedPreviewRequest,
) -> SpeedPreviewResponse:
    """Instantly calculate duration & time saved for the chosen speed and scope."""
    return compute_speed_preview(
        payload.clips,
        speed_factor=payload.speed_factor,
        scope=payload.scope,
        mark_in_sec=payload.mark_in_sec,
        mark_out_sec=payload.mark_out_sec,
    )


@router.post("/apply", response_model=SpeedApplyResponse)
async def apply_speed_change(
    payload: SpeedApplyRequest,
) -> SpeedApplyResponse:
    """Apply native 1.0x / 1.25x / 1.5x OTIO LinearTimeWarp to V1 + A1 on a new Resolve timeline."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    use_marked = payload.scope == "marked_range" or payload.use_mark_in_out
    mark_in = payload.mark_in_sec
    mark_out = payload.mark_out_sec
    project_name = ""
    timeline_name = "Timeline"
    timeline_fps = 24.0

    # Read live context (also resolves Mark In / Mark Out from Resolve if not manually overridden)
    try:
        ctx = await bridge_manager.execute_command(
            "get_speed_context",
            {
                "video_track_index": payload.video_track_index,
                "audio_track_index": payload.audio_track_index,
            },
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    project_name = str(ctx.get("project_name") or "")
    timeline_name = str(ctx.get("timeline_name") or "Timeline")
    timeline_fps = float(ctx.get("timeline_fps") or 24.0)

    if use_marked:
        if mark_in is None or mark_out is None:
            if ctx.get("has_mark_in_out") and ctx.get("mark_in_sec") is not None and ctx.get("mark_out_sec") is not None:
                mark_in = float(ctx["mark_in_sec"])
                mark_out = float(ctx["mark_out_sec"])
        if mark_in is None or mark_out is None or mark_out <= mark_in + 0.04:
            raise HTTPException(
                status_code=400,
                detail="No valid Mark In / Mark Out range found. Press I and O on your DaVinci Resolve timeline (or enter Start / End seconds) first.",
            )

    speed_tag = f"{payload.speed_factor:g}x"
    scope_tag = "Range" if use_marked else "Fast"
    default_tl_name = f"{timeline_name}_{speed_tag}_{scope_tag}"
    target_tl_name = (payload.new_timeline_name or "").strip() or default_tl_name

    # Store tiny OTIO JSON files cleanly in project media dir (zero video files created)
    work_dir = get_project_media_dir("speed", project_name or "_default")
    run_id = uuid.uuid4().hex[:8]
    safe_base = _sanitize_name(timeline_name)
    raw_otio_path = work_dir / f"{safe_base}_{run_id}_src.otio"
    patched_otio_path = work_dir / f"{safe_base}_{run_id}_{speed_tag}.otio"

    # 1. Export active timeline to lightweight .otio JSON (<1s, zero rendering)
    try:
        await bridge_manager.execute_command(
            "export_timeline_otio",
            {"exportPath": str(raw_otio_path)},
            timeout_sec=30.0,
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=f"OTIO export failed: {exc}") from exc

    if not raw_otio_path.is_file():
        raise HTTPException(
            status_code=502,
            detail=f"Resolve reported export success but OTIO file was not written at {raw_otio_path}.",
        )

    # 2. Patch V1 + A1 with frame-locked LinearTimeWarp in pure Python
    try:
        raw_otio = json.loads(raw_otio_path.read_text(encoding="utf-8"))
        patched_otio, stats = patch_otio_timeline(
            raw_otio,
            speed_factor=payload.speed_factor,
            scope="marked_range" if use_marked else "entire_timeline",
            video_track_index=payload.video_track_index,
            audio_track_index=payload.audio_track_index,
            mark_in_sec=mark_in if use_marked else None,
            mark_out_sec=mark_out if use_marked else None,
            new_timeline_name=target_tl_name,
            timeline_fps=timeline_fps,
        )
        patched_otio_path.write_text(
            json.dumps(patched_otio, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to patch OTIO timeline: {exc}") from exc
    finally:
        # Clean up intermediate source export so only the small patched OTIO remains
        try:
            if raw_otio_path.is_file():
                raw_otio_path.unlink()
        except OSError:
            pass

    if stats["retimed_video_clips"] == 0 and stats["retimed_audio_clips"] == 0:
        raise HTTPException(
            status_code=400,
            detail="No clips were found inside the selected scope on Track V1 / A1.",
        )

    # 3. Import patched .otio natively into Resolve as a new non-destructive timeline
    try:
        import_res = await bridge_manager.execute_command(
            "import_timeline_otio",
            {
                "otioPath": str(patched_otio_path),
                "timelineName": target_tl_name,
                "videoTrackIndex": payload.video_track_index,
                "audioTrackIndex": payload.audio_track_index,
            },
            timeout_sec=60.0,
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=f"OTIO import failed: {exc}") from exc

    final_tl_name = str(import_res.get("timeline_name") or target_tl_name)
    saved_sec = float(stats["time_saved_sec"])
    range_note = (
        f" on Mark In/Out ({mark_in:.1f}s – {mark_out:.1f}s)"
        if use_marked and mark_in is not None and mark_out is not None
        else " across entire timeline"
    )
    saved_note = (
        f" Saved {saved_sec:.1f}s."
        if saved_sec > 0.05
        else (" Restored original 1.0× pacing." if abs(payload.speed_factor - 1.0) < 1e-4 else "")
    )

    return SpeedApplyResponse(
        source_timeline=timeline_name,
        new_timeline_name=final_tl_name,
        speed_factor=payload.speed_factor,
        scope="marked_range" if use_marked else "entire_timeline",
        video_track_index=payload.video_track_index,
        audio_track_index=payload.audio_track_index,
        original_duration_sec=float(stats["original_duration_sec"]),
        new_duration_sec=float(stats["new_duration_sec"]),
        time_saved_sec=saved_sec,
        retimed_video_clips=int(stats["retimed_video_clips"]),
        retimed_audio_clips=int(stats["retimed_audio_clips"]),
        split_clips=int(stats["split_clips"]),
        scoped_to_mark_in_out=use_marked,
        mark_in_sec=round(mark_in, 3) if (use_marked and mark_in is not None) else None,
        mark_out_sec=round(mark_out, 3) if (use_marked and mark_out is not None) else None,
        otio_path=str(patched_otio_path),
        bridge_result=import_res,
        message=(
            f"Created native {speed_tag} timeline '{final_tl_name}'{range_note} "
            f"({stats['retimed_video_clips']} V{payload.video_track_index} + "
            f"{stats['retimed_audio_clips']} A{payload.audio_track_index} clip(s) synced, zero re-encoding)."
            f"{saved_note}"
        ),
    )
