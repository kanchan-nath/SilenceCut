"""FastAPI routes for Phase 6 (Tab 4) Auto-BGM upload, peak-sync planning, mixing, and Resolve export."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.bridge.manager import bridge_manager
from app.config import TEMP_ROOT
from app.core.bgm_analyzer import (
    BgmAnalysisResult,
    analyze_bgm_track,
    decode_bgm_to_48k_stereo_wav,
)
from app.core.bgm_arranger import plan_bgm_arrangement
from app.core.bgm_mixer import render_synced_bgm
from app.core.bgm_schemas import (
    BgmPlanRequest,
    BgmPlanResponse,
    BgmRenderRequest,
    BgmRenderResponse,
    BgmUploadResponse,
)

router = APIRouter(prefix="/api/bgm", tags=["bgm"])

ALLOWED_BGM_EXTENSIONS = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}
_ANALYSIS_CACHE: dict[str, BgmAnalysisResult] = {}


def _get_or_analyze(bgm_id: str, raw_wav_path: str) -> BgmAnalysisResult:
    cached = _ANALYSIS_CACHE.get(bgm_id)
    if cached is not None:
        return cached
    wav = Path(raw_wav_path)
    if not wav.is_file():
        raise HTTPException(status_code=404, detail=f"BGM WAV not found: {raw_wav_path}")
    analysis = analyze_bgm_track(wav)
    _ANALYSIS_CACHE[bgm_id] = analysis
    return analysis


@router.post("/upload", response_model=BgmUploadResponse)
async def upload_bgm_track(
    file: UploadFile = File(...),
    job_id: str | None = Form(default=None),
) -> BgmUploadResponse:
    """Upload a BGM track, decode to 48 kHz stereo WAV, and extract beats/peaks/sections."""
    filename = Path(file.filename or "bgm.mp3").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_BGM_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio format '{ext}'. Supported: {', '.join(sorted(ALLOWED_BGM_EXTENSIONS))}",
        )

    resolved_job_id = (job_id or "").strip() or uuid.uuid4().hex[:10]
    bgm_id = uuid.uuid4().hex[:10]
    bgm_dir = TEMP_ROOT / resolved_job_id / "bgm"
    bgm_dir.mkdir(parents=True, exist_ok=True)

    src_upload = bgm_dir / f"upload_{bgm_id}{ext}"
    with src_upload.open("wb") as handle:
        shutil.copyfileobj(file.file, handle)

    raw_wav = bgm_dir / "raw_48k.wav"
    try:
        decode_bgm_to_48k_stereo_wav(src_upload, raw_wav)
        analysis = analyze_bgm_track(raw_wav)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        src_upload.unlink(missing_ok=True)

    _ANALYSIS_CACHE[bgm_id] = analysis

    return BgmUploadResponse(
        job_id=resolved_job_id,
        bgm_id=bgm_id,
        filename=filename,
        raw_wav_path=str(raw_wav.resolve()),
        duration_sec=analysis.duration_sec,
        sample_rate=analysis.sample_rate,
        bpm=analysis.bpm,
        beats_sec=analysis.beats_sec,
        bars_sec=analysis.bars_sec,
        energy_curve=analysis.energy_curve,
        energy_hop_sec=analysis.energy_hop_sec,
        sections=analysis.sections,
        peak_ratio=analysis.peak_ratio,
    )


@router.post("/plan", response_model=BgmPlanResponse)
async def create_bgm_plan(payload: BgmPlanRequest) -> BgmPlanResponse:
    """Generate a peak-synced, bar-quantized BGM arrangement aligned with voiceover and SFX."""
    analysis = _get_or_analyze(payload.bgm_id, payload.raw_wav_path)
    segments, sync_anchors, energy_tl, duck_curve, markers = plan_bgm_arrangement(
        analysis=analysis,
        timeline_duration_sec=payload.timeline_duration_sec,
        speech_intervals=payload.speech_intervals,
        sfx_timestamps_sec=payload.sfx_timestamps_sec,
        manual_anchors=payload.manual_anchors,
        settings=payload.settings,
        timeline_fps=payload.timeline_fps,
    )
    return BgmPlanResponse(
        job_id=payload.job_id,
        bgm_id=payload.bgm_id,
        bpm=analysis.bpm,
        timeline_duration_sec=payload.timeline_duration_sec,
        segments=segments,
        sync_anchors=sync_anchors,
        energy_curve_timeline=energy_tl,
        duck_gain_db_curve=duck_curve,
        curve_hop_sec=analysis.energy_hop_sec,
        markers=markers,
    )


@router.post("/render", response_model=BgmRenderResponse)
async def render_bgm_job(payload: BgmRenderRequest) -> BgmRenderResponse:
    """Render the peak-synced, ducked, vocal-pocket-EQ'd BGM WAV and optionally apply to Track A4."""
    bgm_dir = TEMP_ROOT / payload.job_id / "bgm"
    try:
        result = render_synced_bgm(
            raw_wav_path=payload.raw_wav_path,
            out_dir=bgm_dir,
            segments=payload.segments,
            timeline_duration_sec=payload.timeline_duration_sec,
            speech_intervals=payload.speech_intervals,
            sfx_timestamps_sec=payload.sfx_timestamps_sec,
            settings=payload.settings,
            dialogue_wav_path=payload.dialogue_wav_path,
            dialogue_lufs=payload.dialogue_lufs,
            build_preview_mix=payload.build_preview_mix,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    duration_sec = float(result["duration_sec"])
    duration_frames = max(1, int(round(duration_sec * payload.timeline_fps)))
    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "trackIndex": payload.track_index,
        "replaceExisting": payload.replace_existing,
        "addMarkers": payload.add_markers,
        "filePath": str(result["rendered_bgm_path"]),
        "offsetSec": 0.0,
        "durationFrames": duration_frames,
        "durationMs": int(round(duration_sec * 1000.0)),
        "markers": [m.model_dump() for m in payload.markers] if payload.add_markers else [],
    }

    dispatched = False
    bridge_result = None
    if payload.dispatch_to_resolve:
        if not bridge_manager.is_connected():
            raise HTTPException(
                status_code=503,
                detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
            )
        bridge_result = await bridge_manager.execute_command("apply_bgm", resolve_payload)
        dispatched = True

    return BgmRenderResponse(
        job_id=payload.job_id,
        bgm_id=payload.bgm_id,
        dialogue_lufs=float(result["dialogue_lufs"]),
        bgm_lufs=float(result["bgm_lufs"]),
        rendered_bgm_path=str(result["rendered_bgm_path"]),
        preview_mix_path=result["preview_mix_path"] if isinstance(result["preview_mix_path"], str) else None,
        duration_sec=duration_sec,
        resolve_payload=resolve_payload,
        dispatched=dispatched,
        bridge_result=bridge_result,
    )


@router.get("/audio/{job_id}/{kind}")
async def stream_bgm_audio(job_id: str, kind: str) -> FileResponse:
    """Stream raw, arranged_bgm, or preview_mix WAV for browser auditioning."""
    file_map = {
        "raw": "raw_48k.wav",
        "arranged_bgm": "SilenceCut_BGM_TrackA4.wav",
        "preview_mix": "preview_mix.wav",
    }
    filename = file_map.get(kind)
    if not filename:
        raise HTTPException(status_code=400, detail=f"Invalid audio kind: {kind}")

    target = TEMP_ROOT / job_id / "bgm" / filename
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"BGM audio not rendered yet: {kind}")
    return FileResponse(target, media_type="audio/wav")
