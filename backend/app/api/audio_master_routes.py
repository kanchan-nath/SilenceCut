"""FastAPI routes for Step 13: Final Audio Master (non-destructive duplicated-timeline mastering)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.audio_master_engine import (
    analyze_tracks_from_snapshot,
    list_audio_master_presets,
    render_audio_master,
)
from app.core.audio_master_schemas import (
    AudioMasterApplyRequest,
    AudioMasterApplyResponse,
    AudioMasterPresetInfo,
    AudioMasterRenderRequest,
    AudioMasterRenderResponse,
    AudioMasterScanRequest,
    AudioMasterScanResponse,
)
from app.core.media_storage import find_job_media_file
from app.core.range_scope import filter_items_by_range, resolve_effective_range

router = APIRouter(prefix="/api/audio-master", tags=["audio-master"])


@router.get("/presets", response_model=list[AudioMasterPresetInfo])
async def get_audio_master_presets() -> list[AudioMasterPresetInfo]:
    """Return all built-in mix hierarchy presets (YouTube, Shorts, Cinematic, Podcast)."""
    return list_audio_master_presets()


@router.post("/scan", response_model=AudioMasterScanResponse)
async def scan_timeline_audio(req: AudioMasterScanRequest) -> AudioMasterScanResponse:
    """Scan every audio track and measure every individual clip on the active Resolve timeline."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Run Workspace → Scripts → SilenceCut first.",
        )

    try:
        snapshot = await bridge_manager.execute_command(
            "get_all_audio_tracks_snapshot",
            {},
            timeout_sec=45.0,
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    snap_has_mark = bool(snapshot.get("has_mark_in_out"))
    snap_mark_in = snapshot.get("mark_in_sec") if snap_has_mark else None
    snap_mark_out = snapshot.get("mark_out_sec") if snap_has_mark else None
    try:
        r_in, r_out = resolve_effective_range(
            req.use_mark_in_out, req.mark_in_sec, req.mark_out_sec, snap_mark_in, snap_mark_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    effective_snapshot = snapshot
    if r_in is not None and r_out is not None:
        filtered_tracks = []
        for tr in snapshot.get("tracks") or []:
            tr_copy = dict(tr)
            tr_items = tr.get("items") or []
            tr_copy["items"] = filter_items_by_range(
                tr_items, r_in, r_out, start_key="tl_start", end_key="tl_end"
            )
            filtered_tracks.append(tr_copy)
        effective_snapshot = dict(snapshot)
        effective_snapshot["tracks"] = filtered_tracks

    tracks, total_dur, total_clips, measured_clips, vo_anchor_lufs = await asyncio.to_thread(
        analyze_tracks_from_snapshot,
        effective_snapshot,
        req.settings,
        req.include_disabled_tracks,
    )

    return AudioMasterScanResponse(
        project_name=str(snapshot.get("project_name") or ""),
        timeline_name=str(snapshot.get("timeline_name") or ""),
        timeline_fps=float(snapshot.get("timeline_fps") or 24.0),
        timeline_duration_sec=total_dur,
        audio_track_count=int(snapshot.get("audio_track_count") or len(tracks)),
        total_clips=total_clips,
        measured_clips=measured_clips,
        vo_anchor_lufs=vo_anchor_lufs,
        has_mark_in_out=snap_has_mark,
        mark_in_sec=float(snap_mark_in) if snap_mark_in is not None else None,
        mark_out_sec=float(snap_mark_out) if snap_mark_out is not None else None,
        tracks=tracks,
        settings=req.settings,
    )


@router.post("/render", response_model=AudioMasterRenderResponse)
async def render_master_audio(req: AudioMasterRenderRequest) -> AudioMasterRenderResponse:
    """Render per-clip leveled/ducked WAVs, role stems, and the final mastered stereo mix WAV."""
    try:
        result = await asyncio.to_thread(
            render_audio_master,
            req.tracks,
            req.settings,
            project_name=req.project_name,
            timeline_name=req.timeline_name,
            timeline_duration_sec=req.timeline_duration_sec,
            vo_anchor_lufs=req.vo_anchor_lufs,
            clip_overrides=req.clip_overrides,
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Audio Master render failed: {exc}") from exc


@router.get("/audio/{job_id}/{filename}")
async def stream_audio_master_file(job_id: str, filename: str) -> FileResponse:
    """Stream a rendered Audio Master stem or final mix WAV for in-browser audition."""
    safe_name = Path(filename).name
    if not safe_name.endswith(".wav"):
        raise HTTPException(status_code=400, detail="Only .wav files can be streamed.")

    wav_path = find_job_media_file("audio_master", job_id, safe_name)
    if wav_path is None or not wav_path.is_file():
        raise HTTPException(status_code=404, detail="Rendered Audio Master WAV not found.")

    return FileResponse(
        wav_path,
        media_type="audio/wav",
        filename=safe_name,
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@router.post("/apply", response_model=AudioMasterApplyResponse)
async def apply_audio_master_to_resolve(req: AudioMasterApplyRequest) -> AudioMasterApplyResponse:
    """Duplicate the active Resolve timeline and apply Audio Master non-destructively."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Run Workspace → Scripts → SilenceCut first.",
        )

    clips_payload: list[dict] = []
    if req.output_mode == "in_place_duplicated_timeline":
        for clip in req.rendered_clips:
            if clip.track_index >= 2 and clip.file_path and Path(clip.file_path).is_file():
                clips_payload.append(
                    {
                        "trackIndex": clip.track_index,
                        "clipIndex": clip.clip_index,
                        "role": clip.role,
                        "name": clip.name,
                        "filePath": clip.file_path,
                        "tlStart": clip.tl_start,
                        "tlStartFrame": clip.tl_start_frame,
                        "tlEndFrame": clip.tl_end_frame,
                        "durationMs": int(round(max(0.05, clip.duration_sec) * 1000.0)),
                    }
                )
        if not clips_payload:
            raise HTTPException(
                status_code=400,
                detail="No rendered A2+ clips found to replace. Add SFX/BGM tracks or switch to Per-Role Stems.",
            )
    elif req.output_mode == "single_master":
        if not req.final_mix or not Path(req.final_mix.file_path).is_file():
            raise HTTPException(status_code=400, detail="Final Master Mix WAV is missing. Render first.")
        clips_payload.append(
            {
                "role": "final_mix",
                "label": "Master Mix",
                "filePath": req.final_mix.file_path,
            }
        )
    else:
        for stem in req.stems:
            if stem.file_path and Path(stem.file_path).is_file():
                clips_payload.append(
                    {
                        "role": stem.role,
                        "label": f"Master {stem.label}",
                        "filePath": stem.file_path,
                    }
                )
        if not clips_payload:
            raise HTTPException(status_code=400, detail="No rendered role stem WAVs found. Render first.")

    try:
        res = await bridge_manager.execute_command(
            "apply_audio_master",
            {
                "outputMode": req.output_mode,
                "duplicateTimeline": req.duplicate_timeline,
                "newTimelineSuffix": req.new_timeline_suffix,
                "binName": "SilenceCut_AudioMaster",
                "clips": clips_payload,
                "muteSourceTracks": req.mute_source_tracks,
                "sourceTrackIndices": req.source_track_indices,
                "replaceExisting": req.replace_existing,
                "timelineFps": req.timeline_fps,
                "useMarkInOut": req.use_mark_in_out,
                "markInSec": req.mark_in_sec,
                "markOutSec": req.mark_out_sec,
            },
            timeout_sec=300.0,
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return AudioMasterApplyResponse(
        ok=True,
        output_mode=req.output_mode,
        source_timeline_name=str(res.get("source_timeline_name") or ""),
        timeline_name=str(res.get("timeline_name") or ""),
        duplicated_timeline=bool(res.get("duplicated_timeline", False)),
        replaced_clips=int(res.get("replaced_clips") or 0),
        failed_clips=int(res.get("failed_clips") or 0),
        untouched_tracks=[int(x) for x in (res.get("untouched_tracks") or [])],
        placed_tracks=list(res.get("placed_tracks") or []),
        muted_source_tracks=[int(x) for x in (res.get("muted_source_tracks") or [])],
        removed_previous=int(res.get("removed_previous") or 0),
    )
