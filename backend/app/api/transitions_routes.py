"""FastAPI routes for Tab 9 (Video Transitions — Tech & Documentary Hybrid Engine)."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.media_storage import get_shared_media_dir
from app.core.range_scope import filter_cuts_to_range, resolve_effective_range
from app.core.transitions_engine import (
    TRANSITION_PRESET_MAP,
    TRANSITION_PRESETS,
    auto_select_cuts,
    detect_track_trigger_points,
    render_overlay_transition_mov,
    resolve_effective_sfx,
    write_transition_sfx_wav,
)
from app.core.transitions_schemas import (
    CutDetectionMode,
    TransitionApplyRequest,
    TransitionApplyResponse,
    TransitionAutoPickRequest,
    TransitionAutoPickResponse,
    TransitionPresetInfo,
    TransitionsCutsResponse,
    TransitionSfxPreviewRequest,
    TransitionSfxPreviewResponse,
)

router = APIRouter(prefix="/api/transitions", tags=["transitions"])


@router.get("/presets", response_model=list[TransitionPresetInfo])
async def list_transition_presets() -> list[TransitionPresetInfo]:
    """Return all Tier A (Native Resolve) and Tier B (Lightweight Overlay) transition presets."""
    return TRANSITION_PRESETS


@router.get("/cuts", response_model=TransitionsCutsResponse)
async def list_timeline_cuts(
    track_index: int = Query(default=1, ge=1, le=12),
    detection_mode: CutDetectionMode = Query(default="adjacent_cuts"),
    min_clip_duration_sec: float = Query(default=0.0, ge=0.0, le=30.0),
    use_mark_in_out: bool = Query(default=False),
    mark_in_sec: float | None = Query(default=None),
    mark_out_sec: float | None = Query(default=None),
) -> TransitionsCutsResponse:
    """Inspect a DaVinci Resolve video track for adjacent cut seams or clip start/end triggers."""
    if not bridge_manager.is_connected():
        return TransitionsCutsResponse(
            connected=False,
            track_index=track_index,
            detection_mode=detection_mode,
        )

    try:
        snap = await bridge_manager.execute_command(
            "get_timeline_snapshot",
            {"track_index": track_index},
        )
    except BridgeUnavailableError:
        return TransitionsCutsResponse(
            connected=False,
            track_index=track_index,
            detection_mode=detection_mode,
        )
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    tl_fps = float(snap.get("timeline_fps") or 24.0)
    raw_items = snap.get("items") or []
    snap_has_mark = bool(snap.get("has_mark_in_out"))
    snap_mark_in = snap.get("mark_in_sec") if snap_has_mark else None
    snap_mark_out = snap.get("mark_out_sec") if snap_has_mark else None
    try:
        r_in, r_out = resolve_effective_range(
            use_mark_in_out, mark_in_sec, mark_out_sec, snap_mark_in, snap_mark_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    cuts = detect_track_trigger_points(
        raw_items,
        mode=detection_mode,
        timeline_fps=tl_fps,
        track_index=track_index,
        min_clip_duration_sec=min_clip_duration_sec,
    )
    if r_in is not None and r_out is not None:
        cuts = filter_cuts_to_range(cuts, r_in, r_out, time_key="time_sec")

    return TransitionsCutsResponse(
        connected=True,
        timeline_name=str(snap.get("timeline_name") or ""),
        timeline_fps=tl_fps,
        track_index=int(snap.get("track_index") or track_index),
        video_track_count=max(1, int(snap.get("video_track_count") or 1)),
        detection_mode=detection_mode,
        clip_count=len(raw_items),
        has_mark_in_out=snap_has_mark,
        mark_in_sec=float(snap_mark_in) if snap_mark_in is not None else None,
        mark_out_sec=float(snap_mark_out) if snap_mark_out is not None else None,
        cuts=cuts,
    )


@router.post("/auto-pick", response_model=TransitionAutoPickResponse)
async def auto_pick_transition_cuts(payload: TransitionAutoPickRequest) -> TransitionAutoPickResponse:
    """Select well-spaced cut points so transitions elevate pacing without over-editing."""
    selected = auto_select_cuts(
        payload.cuts,
        mode=payload.mode,
        min_spacing_sec=payload.min_spacing_sec,
        max_count=payload.max_count,
    )
    return TransitionAutoPickResponse(
        selected_cut_indices=selected,
        total_cuts=len(payload.cuts),
        selected_count=len(selected),
        min_spacing_sec=payload.min_spacing_sec,
    )


@router.post("/preview-sfx", response_model=TransitionSfxPreviewResponse)
async def preview_transition_sfx(payload: TransitionSfxPreviewRequest) -> TransitionSfxPreviewResponse:
    """Synthesize a cached transition SFX preview WAV for instant browser auditioning."""
    eff_sfx = resolve_effective_sfx(payload.preset_id, payload.sfx_style)
    if eff_sfx == "none":
        raise HTTPException(status_code=400, detail="SFX is disabled ('none') for this preview.")

    transitions_dir = get_shared_media_dir("transitions")
    key = hashlib.sha256(
        f"v1:{eff_sfx}:{payload.duration_sec:.3f}:{payload.sfx_volume_db:.1f}:{payload.seed}".encode("utf-8")
    ).hexdigest()[:12]
    filename = f"preview_trans_sfx_{eff_sfx}_{key}.wav"
    out_wav = transitions_dir / filename

    if not out_wav.is_file():
        write_transition_sfx_wav(
            out_wav,
            sfx_style=eff_sfx,
            duration_sec=payload.duration_sec,
            volume_db=payload.sfx_volume_db,
            seed=payload.seed,
        )

    return TransitionSfxPreviewResponse(
        audio_url=f"/api/transitions/audio/{filename}",
        sfx_style=eff_sfx,
        duration_sec=round(payload.duration_sec, 3),
    )


@router.get("/audio/{filename}")
async def stream_transition_audio(filename: str) -> FileResponse:
    """Stream synthesized transition SFX WAV."""
    safe_name = Path(filename).name
    if not safe_name.endswith(".wav"):
        raise HTTPException(status_code=400, detail="Only .wav files are served here.")
    target = get_shared_media_dir("transitions") / safe_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Transition SFX not found: {safe_name}")
    return FileResponse(target, media_type="audio/wav")


@router.get("/download/{filename}")
async def download_transition_mov(filename: str) -> FileResponse:
    """Download a rendered ProRes 4444 Alpha + PCM transition overlay `.mov`."""
    safe_name = Path(filename).name
    if not safe_name.endswith(".mov"):
        raise HTTPException(status_code=400, detail="Only .mov files are served here.")
    target = get_shared_media_dir("transitions") / safe_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Transition clip not found: {safe_name}")
    return FileResponse(target, media_type="video/quicktime", filename=safe_name)


@router.post("/apply", response_model=TransitionApplyResponse)
async def apply_transitions(payload: TransitionApplyRequest) -> TransitionApplyResponse:
    """Apply Tier A native Resolve transitions or render & place Tier B lightweight overlay `.mov`s."""
    spec = TRANSITION_PRESET_MAP.get(payload.preset_id)
    if spec is None:
        raise HTTPException(status_code=400, detail=f"Unknown transition preset: {payload.preset_id}")

    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]
    effective_cuts = list(payload.cuts)
    if payload.use_mark_in_out:
        try:
            r_in, r_out = resolve_effective_range(
                True, payload.mark_in_sec, payload.mark_out_sec
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        effective_cuts = filter_cuts_to_range(effective_cuts, r_in, r_out, time_key="time_sec")

    # --- Tier A: Native Resolve AddTransition ---
    if spec.tier == "native":
        if not effective_cuts:
            raise HTTPException(
                status_code=400,
                detail="Select at least one cut point on the timeline for native transitions.",
            )

        resolve_payload = {
            "videoTrackIndex": payload.source_video_track,
            "transitionType": spec.resolve_type or "Cross Dissolve",
            "transitionCategory": spec.resolve_category or "simple",
            "durationFrames": payload.duration_frames,
            "alignment": payload.alignment,
            "cuts": [
                {
                    "cutIndex": c.cut_index,
                    "leftClipIndex": c.left_clip_index,
                    "rightClipIndex": c.right_clip_index,
                    "timeSec": c.time_sec,
                }
                for c in effective_cuts
            ],
        }

        dispatched = False
        bridge_result = None
        if payload.dispatch_to_resolve:
            if not bridge_manager.is_connected():
                raise HTTPException(
                    status_code=503,
                    detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
                )
            try:
                bridge_result = await bridge_manager.execute_command(
                    "apply_native_transitions",
                    resolve_payload,
                )
                dispatched = True
            except BridgeUnavailableError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except BridgeExecutionError as exc:
                if "Unsupported bridge action: apply_native_transitions" in str(exc):
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "Native transitions require the updated SilenceCut.lua bridge. "
                            "Run scripts/install.sh and relaunch Workspace > Scripts > SilenceCut in Resolve."
                        ),
                    ) from exc
                raise HTTPException(status_code=502, detail=str(exc)) from exc

        return TransitionApplyResponse(
            job_id=resolved_job_id,
            preset_id=payload.preset_id,
            tier="native",
            requested_cuts=len(effective_cuts),
            dispatched=dispatched,
            resolve_payload=resolve_payload,
            bridge_result=bridge_result,
        )

    # --- Tier B: Lightweight ProRes 4444 Alpha + Synced SFX Overlay ---
    ov_settings = payload.overlay_settings.model_copy(update={"preset_id": payload.preset_id})
    try:
        render_res = render_overlay_transition_mov(ov_settings)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    placements = [
        {"cutTimeSec": float(c.time_sec), "label": f"Cut #{c.cut_index + 1}"}
        for c in effective_cuts
    ]
    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "videoTrackIndex": payload.overlay_video_track,
        "audioTrackIndex": payload.overlay_audio_track,
        "filePath": render_res.mov_path,
        "durationSec": render_res.duration_sec,
        "hasAudio": render_res.has_audio,
        "usePlayhead": payload.use_playhead or len(placements) == 0,
        "placements": placements,
    }

    dispatched = False
    bridge_result = None
    if payload.dispatch_to_resolve:
        if not bridge_manager.is_connected():
            raise HTTPException(
                status_code=503,
                detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
            )
        try:
            bridge_result = await bridge_manager.execute_command(
                "apply_overlay_transitions",
                resolve_payload,
            )
            dispatched = True
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            if "Unsupported bridge action: apply_overlay_transitions" in str(exc):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Overlay transitions require the updated SilenceCut.lua bridge. "
                        "Run scripts/install.sh and relaunch Workspace > Scripts > SilenceCut in Resolve."
                    ),
                ) from exc
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return TransitionApplyResponse(
        job_id=resolved_job_id,
        preset_id=payload.preset_id,
        tier="overlay",
        requested_cuts=len(placements) if placements else 1,
        dispatched=dispatched,
        mov_path=render_res.mov_path,
        mov_filename=render_res.mov_filename,
        file_size_mb=render_res.file_size_mb,
        cached=render_res.cached,
        has_audio=render_res.has_audio,
        has_alpha=render_res.has_alpha,
        download_url=f"/api/transitions/download/{render_res.mov_filename}",
        sfx_preview_url=(
            f"/api/transitions/audio/{render_res.sfx_preview_filename}"
            if render_res.sfx_preview_filename
            else None
        ),
        resolve_payload=resolve_payload,
        bridge_result=bridge_result,
    )
