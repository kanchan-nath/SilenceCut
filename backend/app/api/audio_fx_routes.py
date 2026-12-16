"""FastAPI routes for Tab 8 (Audio Effects — Clip & Region Creative FX)."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.media_storage import find_job_media_file, get_project_media_dir
from app.core.range_scope import filter_items_by_range, resolve_effective_range
from app.core.audio_fx_engine import (
    AUDIO_FX_PRESETS,
    apply_audio_fx_to_wav,
    extract_audio_segment_wav,
)
from app.core.audio_fx_schemas import (
    AudioFxClipsResponse,
    AudioFxPresetInfo,
    AudioFxProcessRequest,
    AudioFxProcessResponse,
    AudioFxRenderedClipResult,
    TimelineAudioClipInfo,
)
from app.core.voice_enhancer import TimelineAudioClip, assemble_timeline_voice_wav

router = APIRouter(prefix="/api/audio-fx", tags=["audio-fx"])


@router.get("/presets", response_model=list[AudioFxPresetInfo])
async def list_audio_fx_presets() -> list[AudioFxPresetInfo]:
    """Return all built-in Fairlight-style creative Audio FX presets."""
    return AUDIO_FX_PRESETS


@router.get("/clips", response_model=AudioFxClipsResponse)
async def list_resolve_audio_clips(
    track_index: int = Query(default=1, ge=1, le=16),
    use_mark_in_out: bool = Query(default=False),
    mark_in_sec: float | None = Query(default=None),
    mark_out_sec: float | None = Query(default=None),
) -> AudioFxClipsResponse:
    """Inspect clips on a DaVinci Resolve audio track (optionally filtered to Mark In/Out)."""
    if not bridge_manager.is_connected():
        return AudioFxClipsResponse(connected=False, track_index=track_index)

    try:
        snap = await bridge_manager.execute_command(
            "get_audio_track_snapshot",
            {"track_index": track_index},
        )
    except BridgeUnavailableError:
        return AudioFxClipsResponse(connected=False, track_index=track_index)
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

    if r_in is not None and r_out is not None:
        raw_items = filter_items_by_range(raw_items, r_in, r_out, start_key="tl_start", end_key="tl_end")

    clips: list[TimelineAudioClipInfo] = []
    for idx, it in enumerate(raw_items):
        tl_start = max(0.0, float(it.get("tl_start") or 0.0))
        tl_end = max(tl_start, float(it.get("tl_end") or tl_start))
        clips.append(
            TimelineAudioClipInfo(
                clip_index=int(it.get("clip_index", idx)),
                name=str(it.get("name") or f"Clip {idx + 1}"),
                file_path=str(it.get("file_path") or ""),
                tl_start=round(tl_start, 3),
                tl_end=round(tl_end, 3),
                duration_sec=round(max(0.0, tl_end - tl_start), 3),
                src_start_frame=float(it.get("src_start_frame") or 0.0),
                src_end_frame=float(it.get("src_end_frame") or 0.0),
                clip_fps=float(it.get("clip_fps") or tl_fps),
            )
        )

    return AudioFxClipsResponse(
        connected=True,
        timeline_name=str(snap.get("timeline_name") or ""),
        timeline_fps=tl_fps,
        track_index=int(snap.get("track_index") or track_index),
        audio_track_count=max(1, int(snap.get("audio_track_count") or 1)),
        has_mark_in_out=snap_has_mark,
        mark_in_sec=float(snap_mark_in) if snap_mark_in is not None else None,
        mark_out_sec=float(snap_mark_out) if snap_mark_out is not None else None,
        clips=clips,
    )


@router.post("/process", response_model=AudioFxProcessResponse)
async def process_audio_fx(payload: AudioFxProcessRequest) -> AudioFxProcessResponse:
    """Process selected Resolve clips, a timeline time range, or a local file with stacked Audio FX."""
    enabled_steps = [s for s in payload.settings.steps if s.enabled]
    if not enabled_steps:
        raise HTTPException(status_code=400, detail="Enable at least one Audio FX slot before processing.")

    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]
    fx_dir = get_project_media_dir("audio_fx", resolved_job_id)

    rendered_clips: list[AudioFxRenderedClipResult] = []
    resolve_clips_payload: list[dict] = []
    mute_indices: list[int] = []

    if payload.source_mode == "file":
        if not payload.file_path or not payload.file_path.strip():
            raise HTTPException(status_code=400, detail="file_path is required when source_mode='file'.")
        src_path = Path(payload.file_path.strip())
        if not src_path.is_file():
            raise HTTPException(status_code=404, detail=f"File not found: {src_path}")

        raw_name = f"raw_file_{uuid.uuid4().hex[:6]}.wav"
        fx_name = f"SilenceCut_AudioFX_{payload.settings.preset_id}_{uuid.uuid4().hex[:6]}.wav"
        raw_wav = fx_dir / raw_name
        out_wav = fx_dir / fx_name
        try:
            extract_audio_segment_wav(src_path, raw_wav)
            res = apply_audio_fx_to_wav(raw_wav, out_wav, payload.settings)
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        rendered_clips.append(
            AudioFxRenderedClipResult(
                clip_index=None,
                label=src_path.name,
                offset_sec=0.0,
                duration_sec=res.duration_sec,
                output_wav_path=res.output_wav_path,
                preview_url=f"/api/audio-fx/audio/{resolved_job_id}/{fx_name}",
                raw_preview_url=f"/api/audio-fx/audio/{resolved_job_id}/{raw_name}",
                filter_chain=res.filter_chain,
                rms_before_db=res.rms_before_db,
                rms_after_db=res.rms_after_db,
            )
        )
        resolve_clips_payload.append(
            {
                "filePath": res.output_wav_path,
                "offsetSec": 0.0,
                "durationMs": int(round(res.duration_sec * 1000.0)),
                "durationFrames": max(1, int(round(res.duration_sec * payload.timeline_fps))),
                "label": src_path.name,
            }
        )
    else:
        if not bridge_manager.is_connected():
            raise HTTPException(
                status_code=503,
                detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
            )
        try:
            snap = await bridge_manager.execute_command(
                "get_audio_track_snapshot",
                {"track_index": payload.source_audio_track},
            )
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        tl_fps = float(snap.get("timeline_fps") or payload.timeline_fps or 24.0)
        raw_items = snap.get("items") or []
        snap_has_mark = bool(snap.get("has_mark_in_out"))
        snap_mark_in = snap.get("mark_in_sec") if snap_has_mark else None
        snap_mark_out = snap.get("mark_out_sec") if snap_has_mark else None
        try:
            r_in, r_out = resolve_effective_range(
                payload.use_mark_in_out,
                payload.mark_in_sec,
                payload.mark_out_sec,
                snap_mark_in,
                snap_mark_out,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not raw_items:
            raise HTTPException(
                status_code=404,
                detail=f"No audio clips found on Track A{payload.source_audio_track}.",
            )

        if payload.source_mode == "resolve_clips":
            if r_in is not None and r_out is not None:
                in_range_items = filter_items_by_range(raw_items, r_in, r_out, start_key="tl_start", end_key="tl_end")
                if payload.selected_clip_indices:
                    selected_set = set(payload.selected_clip_indices)
                    matched = [it for idx, it in enumerate(in_range_items) if int(it.get("clip_index", idx)) in selected_set]
                else:
                    matched = in_range_items
            else:
                if not payload.selected_clip_indices:
                    raise HTTPException(status_code=400, detail="Select at least one clip to process.")
                selected_set = set(payload.selected_clip_indices)
                matched = [it for idx, it in enumerate(raw_items) if int(it.get("clip_index", idx)) in selected_set]
            if not matched:
                raise HTTPException(status_code=404, detail="None of the selected clip indices were found in range on the track.")

            for it in matched:
                c_idx = int(it.get("clip_index", 0))
                fp = str(it.get("file_path") or "").strip()
                if not fp or not Path(fp).is_file():
                    continue
                tl_start = max(0.0, float(it.get("tl_start") or 0.0))
                tl_end = max(tl_start, float(it.get("tl_end") or tl_start))
                dur = tl_end - tl_start
                if dur <= 0.02:
                    continue
                clip_fps = float(it.get("clip_fps") or tl_fps) or tl_fps
                src_start = max(0.0, float(it.get("src_start_frame") or 0.0) / clip_fps)

                raw_name = f"raw_clip_{c_idx}_{uuid.uuid4().hex[:5]}.wav"
                fx_name = f"SilenceCut_AudioFX_c{c_idx}_{payload.settings.preset_id}_{uuid.uuid4().hex[:5]}.wav"
                raw_wav = fx_dir / raw_name
                out_wav = fx_dir / fx_name
                try:
                    extract_audio_segment_wav(fp, raw_wav, start_sec=src_start, duration_sec=dur)
                    res = apply_audio_fx_to_wav(raw_wav, out_wav, payload.settings)
                except (FileNotFoundError, ValueError, RuntimeError) as exc:
                    raise HTTPException(status_code=500, detail=str(exc)) from exc

                label = str(it.get("name") or f"Clip {c_idx + 1}")
                rendered_clips.append(
                    AudioFxRenderedClipResult(
                        clip_index=c_idx,
                        label=label,
                        offset_sec=round(tl_start, 3),
                        duration_sec=res.duration_sec,
                        output_wav_path=res.output_wav_path,
                        preview_url=f"/api/audio-fx/audio/{resolved_job_id}/{fx_name}",
                        raw_preview_url=f"/api/audio-fx/audio/{resolved_job_id}/{raw_name}",
                        filter_chain=res.filter_chain,
                        rms_before_db=res.rms_before_db,
                        rms_after_db=res.rms_after_db,
                    )
                )
                resolve_clips_payload.append(
                    {
                        "filePath": res.output_wav_path,
                        "offsetSec": round(tl_start, 4),
                        "durationMs": int(round(res.duration_sec * 1000.0)),
                        "durationFrames": max(1, int(round(res.duration_sec * tl_fps))),
                        "label": label,
                    }
                )
                mute_indices.append(c_idx)

            if not rendered_clips:
                raise HTTPException(status_code=404, detail="Selected clips could not be decoded from disk.")
        else:
            # resolve_range: stitch active track and slice [eff_range_start, eff_range_end]
            eff_range_start = r_in if (r_in is not None and r_out is not None) else payload.range_start_sec
            eff_range_end = r_out if (r_in is not None and r_out is not None) else payload.range_end_sec
            if eff_range_end <= eff_range_start:
                raise HTTPException(status_code=400, detail="range_end_sec must be greater than range_start_sec.")

            tl_clips: list[TimelineAudioClip] = []
            for it in raw_items:
                fp = str(it.get("file_path") or "").strip()
                if not fp or not Path(fp).is_file():
                    continue
                tl_start = max(0.0, float(it.get("tl_start") or 0.0))
                tl_end = float(it.get("tl_end") or tl_start)
                if tl_end <= tl_start:
                    continue
                clip_fps = float(it.get("clip_fps") or tl_fps) or tl_fps
                src_sf = float(it.get("src_start_frame") or 0.0)
                src_ef = float(it.get("src_end_frame") or 0.0)
                src_dur = (src_ef - src_sf) / clip_fps if src_ef > src_sf else (tl_end - tl_start)
                tl_clips.append(
                    TimelineAudioClip(
                        file_path=fp,
                        tl_start_sec=tl_start,
                        tl_end_sec=tl_end,
                        src_start_sec=max(0.0, src_sf / clip_fps),
                        src_duration_sec=src_dur,
                        name=str(it.get("name") or Path(fp).name),
                    )
                )

            if not tl_clips:
                raise HTTPException(status_code=404, detail="No decodable clips found on the audio track.")

            stitched_wav = fx_dir / f"stitched_{uuid.uuid4().hex[:5]}.wav"
            raw_name = f"raw_range_{uuid.uuid4().hex[:5]}.wav"
            fx_name = f"SilenceCut_AudioFX_range_{payload.settings.preset_id}_{uuid.uuid4().hex[:5]}.wav"
            raw_wav = fx_dir / raw_name
            out_wav = fx_dir / fx_name
            try:
                assemble_timeline_voice_wav(tl_clips, stitched_wav)
                extract_audio_segment_wav(
                    stitched_wav,
                    raw_wav,
                    start_sec=eff_range_start,
                    duration_sec=eff_range_end - eff_range_start,
                )
                res = apply_audio_fx_to_wav(raw_wav, out_wav, payload.settings)
            except (FileNotFoundError, ValueError, RuntimeError) as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            finally:
                stitched_wav.unlink(missing_ok=True)

            label = f"Range {eff_range_start:.1f}s–{eff_range_end:.1f}s"
            rendered_clips.append(
                AudioFxRenderedClipResult(
                    clip_index=None,
                    label=label,
                    offset_sec=round(eff_range_start, 3),
                    duration_sec=res.duration_sec,
                    output_wav_path=res.output_wav_path,
                    preview_url=f"/api/audio-fx/audio/{resolved_job_id}/{fx_name}",
                    raw_preview_url=f"/api/audio-fx/audio/{resolved_job_id}/{raw_name}",
                    filter_chain=res.filter_chain,
                    rms_before_db=res.rms_before_db,
                    rms_after_db=res.rms_after_db,
                )
            )
            resolve_clips_payload.append(
                {
                    "filePath": res.output_wav_path,
                    "offsetSec": round(eff_range_start, 4),
                    "durationMs": int(round(res.duration_sec * 1000.0)),
                    "durationFrames": max(1, int(round(res.duration_sec * tl_fps))),
                    "label": label,
                }
            )

    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "sourceTrackIndex": payload.source_audio_track,
        "trackIndex": payload.target_audio_track,
        "replaceExisting": payload.replace_existing,
        "muteOriginalClips": payload.mute_original_clips,
        "muteClipIndices": mute_indices,
        "clips": resolve_clips_payload,
        "useMarkInOut": payload.use_mark_in_out,
        "markInSec": payload.mark_in_sec,
        "markOutSec": payload.mark_out_sec,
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
            bridge_result = await bridge_manager.execute_command("apply_audio_fx", resolve_payload)
            dispatched = True
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            if "Unsupported bridge action: apply_audio_fx" in str(exc):
                # Fallback to apply_sfx if older SilenceCut.lua is still running
                fb_clips = [
                    {
                        "filePath": c["filePath"],
                        "trackIndex": payload.target_audio_track,
                        "offsetSec": c["offsetSec"],
                        "durationFrames": c["durationFrames"],
                        "durationMs": c["durationMs"],
                    }
                    for c in resolve_clips_payload
                ]
                try:
                    bridge_result = await bridge_manager.execute_command(
                        "apply_sfx",
                        {
                            "binName": payload.bin_name,
                            "timelineFps": payload.timeline_fps,
                            "clips": fb_clips,
                        },
                    )
                    bridge_result["fallback_used"] = "apply_sfx"
                    dispatched = True
                except BridgeExecutionError as fb_exc:
                    raise HTTPException(status_code=502, detail=str(fb_exc)) from fb_exc
            else:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

    return AudioFxProcessResponse(
        job_id=resolved_job_id,
        clips=rendered_clips,
        dispatched=dispatched,
        resolve_payload=resolve_payload,
        bridge_result=bridge_result,
    )


@router.get("/audio/{job_id}/{filename}")
async def stream_audio_fx_wav(job_id: str, filename: str) -> FileResponse:
    """Stream raw or processed Audio FX WAV for instant A/B auditioning in the browser."""
    safe_name = Path(filename).name
    if not safe_name.endswith(".wav"):
        raise HTTPException(status_code=400, detail="Only .wav files are served here.")
    target = find_job_media_file("audio_fx", job_id, safe_name)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail=f"Audio file not found: {safe_name}")
    return FileResponse(target, media_type="audio/wav")
