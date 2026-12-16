"""FastAPI routes for Tab 5 (Voice Enhancer / Audacity Studio Suite) & Resolve export."""

from __future__ import annotations

import asyncio
import shutil
import uuid
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.media_storage import find_job_media_file, get_project_media_dir
from app.core.range_scope import filter_items_by_range, resolve_effective_range
from app.core.voice_enhancer import (
    VOICE_PRESETS,
    TimelineAudioClip,
    analyze_wav_metrics,
    assemble_timeline_voice_wav,
    enhance_voice_audio,
    extract_voice_source_wav,
)
from app.core.voice_profiler import compute_auto_voice_settings, profile_voice_wav
from app.core.voice_schemas import (
    AudioMetricsModel,
    VoiceAutoProfileRequest,
    VoiceAutoProfileResponse,
    VoiceDiagnosticProfileModel,
    VoiceEnhanceSettingsModel,
    VoiceExtractRequest,
    VoicePresetInfo,
    VoiceProcessRequest,
    VoiceProcessResponse,
    VoiceSourceResponse,
)

router = APIRouter(prefix="/api/voice", tags=["voice"])

ALLOWED_VOICE_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".mp4", ".mov", ".mkv"}


@router.get("/presets", response_model=list[VoicePresetInfo])
async def list_voice_presets() -> list[VoicePresetInfo]:
    """Return built-in studio voice presets including Manual Noise (EQ + Norm Only)."""
    out: list[VoicePresetInfo] = []
    for spec in VOICE_PRESETS.values():
        s_dict = asdict(spec.settings)
        out.append(
            VoicePresetInfo(
                id=spec.id,
                label=spec.label,
                description=spec.description,
                settings=VoiceEnhanceSettingsModel(**s_dict),
            )
        )
    return out


@router.post("/upload", response_model=VoiceSourceResponse)
async def upload_voice_audio(
    file: UploadFile = File(...),
    job_id: str | None = Form(default=None),
) -> VoiceSourceResponse:
    """Upload a voiceover audio/video file, decode to 48 kHz mono WAV, and analyze baseline metrics."""
    filename = Path(file.filename or "voice.wav").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_VOICE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format '{ext}'. Supported: {', '.join(sorted(ALLOWED_VOICE_EXTENSIONS))}",
        )

    resolved_job_id = (job_id or "").strip() or uuid.uuid4().hex[:10]
    voice_dir = get_project_media_dir("voice", resolved_job_id)

    src_upload = voice_dir / f"upload_{uuid.uuid4().hex[:8]}{ext}"
    with src_upload.open("wb") as handle:
        shutil.copyfileobj(file.file, handle)

    raw_wav = voice_dir / "raw_48k.wav"

    def _decode_and_analyze() -> tuple:
        extract_voice_source_wav(src_upload, raw_wav)
        return analyze_wav_metrics(raw_wav)

    try:
        metrics, peaks = await asyncio.to_thread(_decode_and_analyze)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        src_upload.unlink(missing_ok=True)

    return VoiceSourceResponse(
        job_id=resolved_job_id,
        filename=filename,
        raw_wav_path=str(raw_wav.resolve()),
        metrics=AudioMetricsModel(**asdict(metrics)),
        waveform_peaks=peaks,
    )


@router.post("/extract-source", response_model=VoiceSourceResponse)
async def extract_voice_from_source(payload: VoiceExtractRequest) -> VoiceSourceResponse:
    """Extract ALL clips from the chosen Resolve audio track (A1, A2, A3...) or a local file."""
    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]
    voice_dir = get_project_media_dir("voice", resolved_job_id)
    raw_wav = voice_dir / "raw_48k.wav"

    if payload.source_mode == "file":
        if not payload.file_path or not payload.file_path.strip():
            raise HTTPException(status_code=400, detail="file_path is required when source_mode='file'.")
        media_path = payload.file_path.strip()
        filename = Path(media_path).name

        def _extract_file() -> tuple:
            extract_voice_source_wav(media_path, raw_wav)
            return analyze_wav_metrics(raw_wav)

        try:
            metrics, peaks = await asyncio.to_thread(_extract_file)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return VoiceSourceResponse(
            job_id=resolved_job_id,
            filename=filename,
            raw_wav_path=str(raw_wav.resolve()),
            metrics=AudioMetricsModel(**asdict(metrics)),
            waveform_peaks=peaks,
            clip_count=1,
        )

    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut or upload a file directly.",
        )

    source_track = max(1, int(payload.source_audio_track))
    try:
        snap = await bridge_manager.execute_command(
            "get_audio_track_snapshot",
            {"track_index": source_track},
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        if "Unsupported bridge action: get_audio_track_snapshot" in str(exc):
            if source_track > 1:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"Pulling from Audio Track A{source_track} requires the updated SilenceCut.lua bridge. "
                        "Run scripts/install.sh and relaunch Workspace > Scripts > SilenceCut in Resolve."
                    ),
                ) from exc
            try:
                snap = await bridge_manager.execute_command("get_timeline_snapshot", {})
            except (BridgeUnavailableError, BridgeExecutionError) as fb_exc:
                raise HTTPException(status_code=502, detail=str(fb_exc)) from fb_exc
        else:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    tl_fps = float(snap.get("timeline_fps") or 24.0)
    tl_name = str(snap.get("timeline_name") or "Resolve Timeline")
    audio_track_count = int(snap.get("audio_track_count") or max(1, source_track))
    items = snap.get("items") or []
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

    if r_in is not None and r_out is not None:
        items = filter_items_by_range(items, r_in, r_out, start_key="tl_start", end_key="tl_end")

    clips: list[TimelineAudioClip] = []
    for it in items:
        fp = str(it.get("file_path") or "").strip()
        if not fp or not Path(fp).is_file():
            continue
        tl_start = max(0.0, float(it.get("tl_start") or 0.0))
        tl_end = float(it.get("tl_end") or tl_start)
        if tl_end <= tl_start:
            continue
        clip_fps = float(it.get("clip_fps") or 0.0)
        if clip_fps <= 0.0:
            clip_fps = tl_fps
        src_start_frame = float(it.get("src_start_frame") or 0.0)
        src_end_frame = float(it.get("src_end_frame") or 0.0)
        src_start_sec = max(0.0, src_start_frame / clip_fps)
        if src_end_frame > src_start_frame:
            src_dur_sec = (src_end_frame - src_start_frame) / clip_fps
        else:
            src_dur_sec = tl_end - tl_start
        if r_in is not None and r_out is not None:
            clamped_start = max(tl_start, r_in)
            clamped_end = min(tl_end, r_out)
            if clamped_end <= clamped_start:
                continue
            trim_head = clamped_start - tl_start
            src_start_sec += trim_head
            src_dur_sec = clamped_end - clamped_start
            tl_start = clamped_start - r_in
            tl_end = clamped_end - r_in
        clips.append(
            TimelineAudioClip(
                file_path=fp,
                tl_start_sec=tl_start,
                tl_end_sec=tl_end,
                src_start_sec=src_start_sec,
                src_duration_sec=src_dur_sec,
                name=str(it.get("name") or Path(fp).name),
            )
        )

    if not clips:
        range_note = f" within {r_in:.2f}s–{r_out:.2f}s" if (r_in is not None and r_out is not None) else ""
        raise HTTPException(
            status_code=404,
            detail=f"No valid audio clips found on Track A{source_track} of timeline '{tl_name}'{range_note}.",
        )

    def _assemble_and_analyze() -> tuple:
        _, count = assemble_timeline_voice_wav(clips, raw_wav)
        m, pks = analyze_wav_metrics(raw_wav)
        return count, m, pks

    try:
        clip_count, metrics, peaks = await asyncio.to_thread(_assemble_and_analyze)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    range_tag = f" [{r_in:.1f}s–{r_out:.1f}s]" if (r_in is not None and r_out is not None) else ""
    return VoiceSourceResponse(
        job_id=resolved_job_id,
        filename=f"{tl_name} · Track A{source_track}{range_tag} ({clip_count} clips)",
        raw_wav_path=str(raw_wav.resolve()),
        metrics=AudioMetricsModel(**asdict(metrics)),
        waveform_peaks=peaks,
        clip_count=clip_count,
        source_audio_track=source_track,
        audio_track_count=audio_track_count,
        has_mark_in_out=snap_has_mark,
        mark_in_sec=float(r_in) if r_in is not None else (float(snap_mark_in) if snap_mark_in is not None else None),
        mark_out_sec=float(r_out) if r_out is not None else (float(snap_mark_out) if snap_mark_out is not None else None),
    )


@router.post("/auto-profile", response_model=VoiceAutoProfileResponse)
async def auto_profile_voice(payload: VoiceAutoProfileRequest) -> VoiceAutoProfileResponse:
    """Analyze voiceover acoustics (pitch, hum, clipping, clicks, mud, sibilance, floor) & auto-tune DSP."""
    def _run_profile() -> tuple:
        prof = profile_voice_wav(payload.raw_wav_path)
        rec, fixes = compute_auto_voice_settings(prof, base_preset=payload.base_preset)
        return prof, rec, fixes

    try:
        prof, rec, fixes = await asyncio.to_thread(_run_profile)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return VoiceAutoProfileResponse(
        profile=VoiceDiagnosticProfileModel(**asdict(prof)),
        recommended_settings=VoiceEnhanceSettingsModel(**asdict(rec)),
        applied_fixes=fixes,
    )


@router.post("/process", response_model=VoiceProcessResponse)
async def process_voice_audio(payload: VoiceProcessRequest) -> VoiceProcessResponse:
    """Apply Audacity-class studio voice mastering (optionally auto-profiled) & send to Resolve."""
    voice_dir = get_project_media_dir("voice", payload.job_id)
    out_wav = voice_dir / "SilenceCut_Voice_Enhanced.wav"

    def _run_process() -> tuple:
        auto_prof_model: VoiceDiagnosticProfileModel | None = None
        applied_fixes: list[str] = []
        if payload.auto_master:
            prof = profile_voice_wav(payload.raw_wav_path)
            core_settings, applied_fixes = compute_auto_voice_settings(
                prof, base_preset=payload.settings.preset
            )
            auto_prof_model = VoiceDiagnosticProfileModel(**asdict(prof))
        else:
            core_settings = payload.settings.to_core()

        res = enhance_voice_audio(
            input_wav_path=payload.raw_wav_path,
            output_wav_path=out_wav,
            settings=core_settings,
        )
        return res, auto_prof_model, applied_fixes

    try:
        result, auto_prof_model, applied_fixes = await asyncio.to_thread(_run_process)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    offset_sec = (
        max(0.0, float(payload.mark_in_sec))
        if (payload.use_mark_in_out and payload.mark_in_sec is not None)
        else 0.0
    )
    duration_frames = max(1, int(round(result.duration_sec * payload.timeline_fps)))
    in_place_original = payload.track_index == payload.source_audio_track
    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "sourceTrackIndex": payload.source_audio_track,
        "trackIndex": payload.track_index,
        "replaceExisting": payload.replace_existing,
        "replaceOriginalInPlace": in_place_original,
        "muteOriginalTrack": False if in_place_original else payload.mute_original_track,
        "filePath": result.output_wav_path,
        "offsetSec": offset_sec,
        "durationFrames": duration_frames,
        "durationMs": int(round(result.duration_sec * 1000.0)),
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
            bridge_result = await bridge_manager.execute_command("apply_voice", resolve_payload)
            dispatched = True
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            if "Unsupported bridge action: apply_voice" in str(exc):
                fallback_payload = {
                    "binName": payload.bin_name,
                    "timelineFps": payload.timeline_fps,
                    "clips": [
                        {
                            "filePath": result.output_wav_path,
                            "trackIndex": payload.track_index,
                            "recordFrame": payload.timeline_start_frame,
                            "offsetSec": offset_sec,
                            "durationFrames": duration_frames,
                            "durationMs": int(round(result.duration_sec * 1000.0)),
                            "category": "voice",
                            "label": "SilenceCut_Voice_Enhanced",
                        }
                    ],
                }
                try:
                    bridge_result = await bridge_manager.execute_command("apply_sfx", fallback_payload)
                    bridge_result["fallback_used"] = "apply_sfx"
                    dispatched = True
                except BridgeExecutionError as fallback_exc:
                    raise HTTPException(status_code=502, detail=str(fallback_exc)) from fallback_exc
            else:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

    return VoiceProcessResponse(
        job_id=payload.job_id,
        output_wav_path=result.output_wav_path,
        duration_sec=result.duration_sec,
        sample_rate=result.sample_rate,
        bit_depth=result.bit_depth,
        filter_chain=result.filter_chain,
        before_metrics=AudioMetricsModel(**asdict(result.before_metrics)),
        after_metrics=AudioMetricsModel(**asdict(result.after_metrics)),
        before_peaks=result.before_peaks,
        after_peaks=result.after_peaks,
        resolve_payload=resolve_payload,
        dispatched=dispatched,
        bridge_result=bridge_result,
        auto_profile=auto_prof_model,
        applied_fixes=applied_fixes,
    )


@router.get("/audio/{job_id}/{kind}")
async def stream_voice_audio(job_id: str, kind: str) -> FileResponse:
    """Stream raw or enhanced voiceover WAV for instant A/B auditioning in the browser."""
    file_map = {
        "raw": "raw_48k.wav",
        "enhanced": "SilenceCut_Voice_Enhanced.wav",
    }
    filename = file_map.get(kind)
    if not filename:
        raise HTTPException(status_code=400, detail=f"Invalid audio kind: {kind}")

    target = find_job_media_file("voice", job_id, filename)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail=f"Voice audio not available yet: {kind}")
    return FileResponse(target, media_type="audio/wav")
