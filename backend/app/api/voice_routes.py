"""FastAPI routes for Tab 5 (Voice Enhancer / Studio Mic Mastering) & Resolve export."""

from __future__ import annotations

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
from app.config import TEMP_ROOT
from app.core.voice_enhancer import (
    VOICE_PRESETS,
    TimelineAudioClip,
    analyze_wav_metrics,
    assemble_timeline_voice_wav,
    enhance_voice_audio,
    extract_voice_source_wav,
)
from app.core.voice_schemas import (
    AudioMetricsModel,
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
    voice_dir = TEMP_ROOT / resolved_job_id / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)

    src_upload = voice_dir / f"upload_{uuid.uuid4().hex[:8]}{ext}"
    with src_upload.open("wb") as handle:
        shutil.copyfileobj(file.file, handle)

    raw_wav = voice_dir / "raw_48k.wav"
    try:
        extract_voice_source_wav(src_upload, raw_wav)
        metrics, peaks = analyze_wav_metrics(raw_wav)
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
    voice_dir = TEMP_ROOT / resolved_job_id / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    raw_wav = voice_dir / "raw_48k.wav"

    if payload.source_mode == "file":
        if not payload.file_path or not payload.file_path.strip():
            raise HTTPException(status_code=400, detail="file_path is required when source_mode='file'.")
        media_path = payload.file_path.strip()
        filename = Path(media_path).name
        try:
            extract_voice_source_wav(media_path, raw_wav)
            metrics, peaks = analyze_wav_metrics(raw_wav)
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
            # Fallback for older Lua worker on Track 1: still pull ALL cut clips from timeline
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
        # Audio-only clips in Resolve sometimes report src_end_frame == 0; fall back to timeline clip span
        if src_end_frame > src_start_frame:
            src_dur_sec = (src_end_frame - src_start_frame) / clip_fps
        else:
            src_dur_sec = tl_end - tl_start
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
        raise HTTPException(
            status_code=404,
            detail=f"No valid audio clips found on Track A{source_track} of timeline '{tl_name}'.",
        )

    try:
        _, clip_count = assemble_timeline_voice_wav(clips, raw_wav)
        metrics, peaks = analyze_wav_metrics(raw_wav)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return VoiceSourceResponse(
        job_id=resolved_job_id,
        filename=f"{tl_name} · Track A{source_track} ({clip_count} clips)",
        raw_wav_path=str(raw_wav.resolve()),
        metrics=AudioMetricsModel(**asdict(metrics)),
        waveform_peaks=peaks,
        clip_count=clip_count,
        source_audio_track=source_track,
        audio_track_count=audio_track_count,
    )


@router.post("/process", response_model=VoiceProcessResponse)
async def process_voice_audio(payload: VoiceProcessRequest) -> VoiceProcessResponse:
    """Apply studio voice mastering (EQ, sharpen, optional denoise, compression, LUFS norm) & optionally send to Resolve."""
    voice_dir = TEMP_ROOT / payload.job_id / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    out_wav = voice_dir / "SilenceCut_Voice_Enhanced.wav"

    try:
        result = enhance_voice_audio(
            input_wav_path=payload.raw_wav_path,
            output_wav_path=out_wav,
            settings=payload.settings.to_core(),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    duration_frames = max(1, int(round(result.duration_sec * payload.timeline_fps)))
    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "sourceTrackIndex": payload.source_audio_track,
        "trackIndex": payload.track_index,
        "replaceExisting": payload.replace_existing,
        "muteOriginalTrack": payload.mute_original_track,
        "filePath": result.output_wav_path,
        "offsetSec": 0.0,
        "durationFrames": duration_frames,
        "durationMs": int(round(result.duration_sec * 1000.0)),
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
                            "offsetSec": 0.0,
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

    target = TEMP_ROOT / job_id / "voice" / filename
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Voice audio not available yet: {kind}")
    return FileResponse(target, media_type="audio/wav")
