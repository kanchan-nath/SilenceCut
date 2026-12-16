"""FastAPI routes for Tab 6 (Hand-Drawn Markings — 60 fps Muxed ProRes 4444 + Scratch SFX)."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.markings_audio import write_scratch_wav
from app.core.markings_engine import (
    COLOR_PRESETS,
    SCRATCH_PRESETS,
    STYLE_PRESETS,
    render_marking_mov,
)
from app.core.media_storage import get_shared_media_dir
from app.core.range_scope import fetch_resolve_mark_in_out, filter_cuts_to_range, resolve_effective_range
from app.core.markings_schemas import (
    MarkingRenderRequest,
    MarkingRenderResponse,
    MarkingsPresetsResponse,
    PlayheadInfoResponse,
    ScratchPreviewRequest,
    ScratchPreviewResponse,
)

router = APIRouter(prefix="/api/markings", tags=["markings"])


@router.get("/presets", response_model=MarkingsPresetsResponse)
async def get_markings_presets() -> MarkingsPresetsResponse:
    """Return built-in hand-drawn marking styles, color presets, and scratch SFX profiles."""
    return MarkingsPresetsResponse(
        styles=STYLE_PRESETS,
        scratch_sounds=SCRATCH_PRESETS,
        colors=COLOR_PRESETS,
    )


@router.get("/playhead", response_model=PlayheadInfoResponse)
async def get_resolve_playhead() -> PlayheadInfoResponse:
    """Query the current DaVinci Resolve playhead timestamp and track counts."""
    if not bridge_manager.is_connected():
        return PlayheadInfoResponse(connected=False)

    try:
        data = await bridge_manager.execute_command("get_playhead_info", {})
    except (BridgeUnavailableError, BridgeExecutionError):
        # Graceful fallback if older SilenceCut.lua is running without get_playhead_info
        status = bridge_manager.status()
        return PlayheadInfoResponse(
            connected=bool(status.get("connected")),
            timeline_name=str(status.get("timeline_name") or ""),
            timeline_fps=float(status.get("timeline_fps") or 24.0),
            playhead_sec=0.0,
            timecode="01:00:00:00",
        )

    has_mark = bool(data.get("has_mark_in_out"))
    return PlayheadInfoResponse(
        connected=True,
        timeline_name=str(data.get("timeline_name") or ""),
        timeline_fps=float(data.get("timeline_fps") or 24.0),
        playhead_sec=max(0.0, float(data.get("playhead_sec") or 0.0)),
        timecode=str(data.get("timecode") or "01:00:00:00"),
        video_track_count=max(1, int(data.get("video_track_count") or 1)),
        audio_track_count=max(1, int(data.get("audio_track_count") or 1)),
        has_mark_in_out=has_mark,
        mark_in_sec=float(data["mark_in_sec"]) if has_mark and data.get("mark_in_sec") is not None else None,
        mark_out_sec=float(data["mark_out_sec"]) if has_mark and data.get("mark_out_sec") is not None else None,
    )


@router.post("/preview-audio", response_model=ScratchPreviewResponse)
async def preview_scratch_audio(payload: ScratchPreviewRequest) -> ScratchPreviewResponse:
    """Synthesize a lightweight 48 kHz scratch preview WAV for browser canvas playback."""
    markings_dir = get_shared_media_dir("markings")
    key_raw = (
        f"v2:{payload.scratch_sound}:{payload.draw_duration_sec:.3f}:{payload.total_duration_sec:.3f}:"
        f"{payload.scratch_volume_db:.1f}:{payload.style}:{payload.seed}"
    )
    digest = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:12]
    filename = f"preview_scratch_{payload.scratch_sound}_{digest}.wav"
    out_wav = markings_dir / filename

    if not out_wav.is_file():
        write_scratch_wav(
            out_wav,
            scratch_sound=payload.scratch_sound,
            draw_duration_sec=payload.draw_duration_sec,
            total_duration_sec=payload.total_duration_sec,
            volume_db=payload.scratch_volume_db,
            style=payload.style,
            seed=payload.seed,
        )

    return ScratchPreviewResponse(
        audio_url=f"/api/markings/audio/{filename}",
        duration_sec=round(payload.total_duration_sec, 3),
        draw_duration_sec=round(payload.draw_duration_sec, 3),
        scratch_sound=payload.scratch_sound,
    )


@router.get("/audio/{filename}")
async def stream_marking_audio(filename: str) -> FileResponse:
    """Stream synthesized pen-on-paper scratch WAV for live browser auditioning."""
    safe_name = Path(filename).name
    if not safe_name.endswith(".wav"):
        raise HTTPException(status_code=400, detail="Only .wav files are served here.")
    target = get_shared_media_dir("markings") / safe_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Audio preview not found: {safe_name}")
    return FileResponse(target, media_type="audio/wav")


@router.get("/download/{filename}")
async def download_marking_mov(filename: str) -> FileResponse:
    """Download a rendered 60 fps ProRes 4444 (Alpha) + PCM .mov marking clip."""
    safe_name = Path(filename).name
    if not safe_name.endswith(".mov"):
        raise HTTPException(status_code=400, detail="Only .mov files are served here.")
    target = get_shared_media_dir("markings") / safe_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Marking clip not found: {safe_name}")
    return FileResponse(target, media_type="video/quicktime", filename=safe_name)


@router.post("/render", response_model=MarkingRenderResponse)
async def render_and_optionally_dispatch_marking(
    payload: MarkingRenderRequest,
) -> MarkingRenderResponse:
    """Render (or load cached) 60 fps Muxed ProRes 4444 .mov and optionally place in DaVinci Resolve."""
    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]

    try:
        result = render_marking_mov(payload.settings)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    r_in, r_out = None, None
    if payload.use_mark_in_out:
        snap_in, snap_out = None, None
        if (payload.mark_in_sec is None or payload.mark_out_sec is None) and bridge_manager.is_connected():
            try:
                mk = await fetch_resolve_mark_in_out(bridge_manager)
                if mk.get("has_mark_in_out"):
                    snap_in = mk.get("mark_in_sec")
                    snap_out = mk.get("mark_out_sec")
            except (BridgeUnavailableError, BridgeExecutionError):
                pass
        try:
            r_in, r_out = resolve_effective_range(True, payload.mark_in_sec, payload.mark_out_sec, snap_in, snap_out)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    target_placements = list(payload.placements)
    if r_in is not None and r_out is not None:
        if target_placements:
            target_placements = filter_cuts_to_range(target_placements, r_in, r_out, time_key="offset_sec")
        else:
            placements_out = [{"offsetSec": float(r_in), "label": f"Mark In ({r_in:.1f}s)"}]
            target_placements = []
        if target_placements:
            placements_out = [
                {"offsetSec": float(p.offset_sec), "label": p.label}
                for p in target_placements
            ]
    else:
        placements_out = [
            {"offsetSec": float(p.offset_sec), "label": p.label}
            for p in target_placements
        ]

    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "videoTrackIndex": payload.video_track_index,
        "audioTrackIndex": payload.audio_track_index,
        "filePath": result.mov_path,
        "durationSec": result.duration_sec,
        "durationMs": int(round(result.duration_sec * 1000.0)),
        "hasAudio": result.has_audio,
        "usePlayhead": payload.use_playhead and len(placements_out) == 0,
        "placements": placements_out,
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
            bridge_result = await bridge_manager.execute_command("apply_markings", resolve_payload)
            dispatched = True
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            if "Unsupported bridge action: apply_markings" in str(exc):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Placing Hand-Drawn Markings requires the updated SilenceCut.lua bridge. "
                        "Run scripts/install.sh and relaunch Workspace > Scripts > SilenceCut in Resolve."
                    ),
                ) from exc
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return MarkingRenderResponse(
        job_id=resolved_job_id,
        mov_path=result.mov_path,
        mov_filename=result.mov_filename,
        file_size_mb=result.file_size_mb,
        cached=result.cached,
        width=result.width,
        height=result.height,
        fps=result.fps,
        duration_sec=result.duration_sec,
        draw_duration_sec=result.draw_duration_sec,
        hold_duration_sec=result.hold_duration_sec,
        fade_out_sec=result.fade_out_sec,
        has_audio=result.has_audio,
        has_alpha=result.has_alpha,
        codec_name=result.codec_name,
        download_url=f"/api/markings/download/{result.mov_filename}",
        audio_preview_url=(
            f"/api/markings/audio/{result.audio_preview_filename}"
            if result.audio_preview_filename
            else None
        ),
        resolve_payload=resolve_payload,
        dispatched=dispatched,
        bridge_result=bridge_result,
    )
