"""Core HTTP API routes for health, timeline, silence removal, and OGraf captions."""

from __future__ import annotations

import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import psutil
from fastapi import APIRouter, HTTPException

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.config import (
    MIN_AVAILABLE_RAM_MB,
    OGRAF_SOURCE_DIR,
    RESOLVE_OGRAF_DIR,
    SAMPLE_RATE_HZ,
    SUPPORTED_WHISPER_MODELS,
    TEMP_ROOT,
)
from app.core.chunker import (
    build_ograf_caption_payload,
    chunk_words_into_cues,
    hex_to_rgb_floats,
)
from app.core.ffmpeg_io import (
    cleanup_job_dir,
    compute_waveform_peaks,
    extract_audio_16k_mono,
    read_wav_float32,
)
from app.core.silence import (
    detect_speech_intervals,
    map_clip_intervals_to_kept_segments,
)
from app.core.transcribe import (
    InsufficientMemoryError,
    WhisperUnavailableError,
    transcribe_wav_local,
)
from app.models.schemas import (
    CaptionApplyRequest,
    CaptionRechunkRequest,
    CaptionRechunkResponse,
    CaptionTranscribeRequest,
    CaptionTranscribeResponse,
    KeptSegment,
    SilenceAnalyzeRequest,
    SilenceAnalyzeResponse,
    SilenceApplyRequest,
    TimelineSnapshot,
    WordTiming,
)

router = APIRouter(prefix="/api", tags=["silencecut"])

# Hardware rule (ARCHITECTURE.md): serialize heavy DSP/ML jobs to protect M2 16 GB RAM.
_heavy_job_lock = asyncio.Lock()


def get_system_health() -> dict[str, Any]:
    """Read local RAM and /tmp disk headroom metrics for MacBook health monitoring."""
    vm = psutil.virtual_memory()
    available_mb = round(vm.available / (1024 * 1024), 1)
    total_mb = round(vm.total / (1024 * 1024), 1)

    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    disk = shutil.disk_usage(TEMP_ROOT)
    temp_free_gb = round(disk.free / (1024**3), 2)

    return {
        "available_ram_mb": available_mb,
        "total_ram_mb": total_mb,
        "min_required_ram_mb": MIN_AVAILABLE_RAM_MB,
        "memory_ok": available_mb >= MIN_AVAILABLE_RAM_MB,
        "temp_free_gb": temp_free_gb,
        "temp_root": str(TEMP_ROOT),
    }


def _ensure_memory_headroom() -> None:
    health = get_system_health()
    if not health["memory_ok"]:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Low free RAM ({health['available_ram_mb']} MB < {MIN_AVAILABLE_RAM_MB} MB guard). "
                "Close heavy apps before running silence analysis."
            ),
        )


def _process_file_audio(
    file_path: str | Path,
    wav_path: Path,
    params,
    start_sec: float | None = None,
    duration_sec: float | None = None,
    bins_per_clip: int = 120,
) -> tuple[float, list[tuple[float, float]], list[float]]:
    """Extract WAV to /tmp, run hybrid VAD + RMS dB analysis, and return duration, intervals, peaks."""
    extract_audio_16k_mono(file_path, wav_path, start_sec=start_sec, duration_sec=duration_sec)
    samples, sr = read_wav_float32(wav_path)
    actual_duration = samples.size / float(sr or SAMPLE_RATE_HZ)
    intervals = detect_speech_intervals(samples, sr, params)
    peaks = compute_waveform_peaks(samples, num_bins=bins_per_clip)
    return actual_duration, intervals, peaks


def _downsample_peak_list(peaks: list[float], target_bins: int = 400) -> list[float]:
    """Resample combined per-clip peak arrays into fixed target_bins for UI rendering."""
    if not peaks:
        return []
    arr = np.asarray(peaks, dtype=np.float32)
    return compute_waveform_peaks(arr, num_bins=target_bins)


def _resolve_ograf_template_path(explicit_path: str | None) -> str:
    """Resolve the best available SilenceCutPopUp OGraf manifest path for Resolve ImportMedia."""
    if explicit_path:
        return explicit_path
    installed = RESOLVE_OGRAF_DIR / "SilenceCutPopUp" / "SilenceCutPopUp.ograf.json"
    if installed.is_file():
        return str(installed)
    repo_manifest = OGRAF_SOURCE_DIR / "SilenceCutPopUp.ograf.json"
    return str(repo_manifest)


@router.get("/health")
async def api_health() -> dict[str, Any]:
    """Return backend liveness, M2 memory/disk headroom, Whisper models, and Resolve bridge status."""
    return {
        "status": "ok",
        "service": "SilenceCut",
        "version": "2.0.0",
        "busy": _heavy_job_lock.locked(),
        "system": get_system_health(),
        "bridge": bridge_manager.status(),
        "whisper_models": SUPPORTED_WHISPER_MODELS,
    }


@router.get("/timeline/snapshot", response_model=TimelineSnapshot)
async def get_timeline_snapshot() -> TimelineSnapshot:
    """Fetch the active DaVinci Resolve timeline clip list via the Lua/OFX bridge."""
    try:
        raw = await bridge_manager.execute_command("get_timeline_snapshot", timeout_sec=30.0)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return TimelineSnapshot.model_validate(raw)


@router.post("/silence/analyze", response_model=SilenceAnalyzeResponse)
async def analyze_silence(req: SilenceAnalyzeRequest) -> SilenceAnalyzeResponse:
    """Extract audio to /tmp, detect speech across timeline clips or a standalone file, and clean /tmp."""
    if _heavy_job_lock.locked():
        raise HTTPException(status_code=409, detail="Another heavy job is currently running.")

    async with _heavy_job_lock:
        _ensure_memory_headroom()
        job_id = uuid.uuid4().hex[:12]
        job_dir = TEMP_ROOT / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        try:
            if req.source_mode == "resolve_timeline":
                return await _analyze_resolve_timeline(job_id, job_dir, req)
            return await _analyze_single_file(job_id, job_dir, req)
        finally:
            cleanup_job_dir(job_dir)


async def _analyze_resolve_timeline(
    job_id: str,
    job_dir: Path,
    req: SilenceAnalyzeRequest,
) -> SilenceAnalyzeResponse:
    """Analyze every clip on Track V1 of the active Resolve timeline using each clip's native FPS."""
    try:
        raw_snap = await bridge_manager.execute_command("get_timeline_snapshot", timeout_sec=30.0)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    snapshot = TimelineSnapshot.model_validate(raw_snap)
    if not snapshot.items:
        raise HTTPException(status_code=400, detail="Active Resolve timeline has no video clips on V1.")

    kept_segments: list[KeptSegment] = []
    combined_peaks: list[float] = []
    total_duration_sec = 0.0

    for clip in snapshot.items:
        if not clip.file_path:
            continue
        clip_fps = clip.clip_fps if clip.clip_fps > 0 else (snapshot.timeline_fps or 24.0)
        src_start_sec = max(0.0, clip.src_start_frame / clip_fps)
        used_frames = max(0, clip.src_end_frame - clip.src_start_frame)
        if used_frames <= 0:
            continue
        clip_duration_sec = used_frames / clip_fps
        wav_path = job_dir / f"clip_{clip.clip_index}.wav"

        try:
            actual_dur, intervals, peaks = await asyncio.to_thread(
                _process_file_audio,
                clip.file_path,
                wav_path,
                req.params,
                src_start_sec,
                clip_duration_sec,
                120,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            wav_path.unlink(missing_ok=True)

        total_duration_sec += clip_duration_sec if actual_dur <= 0 else actual_dur
        combined_peaks.extend(peaks)
        clip_segments = map_clip_intervals_to_kept_segments(
            clip,
            intervals,
            start_index=len(kept_segments),
        )
        kept_segments.extend(clip_segments)

    kept_duration_sec = sum(max(0.0, seg.end_sec - seg.start_sec) for seg in kept_segments)
    removed_silence_sec = max(0.0, total_duration_sec - kept_duration_sec)
    return SilenceAnalyzeResponse(
        job_id=job_id,
        timeline_name=snapshot.timeline_name or "Resolve Timeline",
        duration_sec=round(total_duration_sec, 3),
        kept_duration_sec=round(kept_duration_sec, 3),
        removed_silence_sec=round(removed_silence_sec, 3),
        fps=snapshot.timeline_fps or req.fps,
        kept_segments=kept_segments,
        waveform_peaks=_downsample_peak_list(combined_peaks, target_bins=400),
    )


async def _analyze_single_file(
    job_id: str,
    job_dir: Path,
    req: SilenceAnalyzeRequest,
) -> SilenceAnalyzeResponse:
    """Analyze a standalone local media file without needing an active Resolve bridge."""
    if not req.file_path:
        raise HTTPException(status_code=400, detail="file_path is required when source_mode='file'.")

    src_path = Path(req.file_path)
    wav_path = job_dir / "source.wav"
    try:
        duration_sec, intervals, peaks = await asyncio.to_thread(
            _process_file_audio,
            src_path,
            wav_path,
            req.params,
            None,
            None,
            400,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    fps = req.fps if req.fps > 0 else 24.0
    total_frames = int(round(duration_sec * fps))
    kept_segments = [
        KeptSegment(
            index=idx,
            clip_index=0,
            media_pool_item_id="",
            name=src_path.name,
            file_path=str(src_path),
            start_sec=round(s, 4),
            end_sec=round(e, 4),
            start_frame=max(0, int(round(s * fps))),
            end_frame=min(total_frames, int(round(e * fps))),
            clip_fps=fps,
        )
        for idx, (s, e) in enumerate(intervals)
        if int(round(e * fps)) > int(round(s * fps))
    ]
    kept_duration_sec = sum(max(0.0, seg.end_sec - seg.start_sec) for seg in kept_segments)
    return SilenceAnalyzeResponse(
        job_id=job_id,
        timeline_name=src_path.stem,
        duration_sec=round(duration_sec, 3),
        kept_duration_sec=round(kept_duration_sec, 3),
        removed_silence_sec=round(max(0.0, duration_sec - kept_duration_sec), 3),
        fps=fps,
        kept_segments=kept_segments,
        waveform_peaks=peaks,
    )


@router.post("/silence/apply")
async def apply_silence_cuts(req: SilenceApplyRequest) -> dict[str, Any]:
    """Send approved kept segments to DaVinci Resolve to build the non-destructive cut timeline."""
    if not req.kept_segments:
        raise HTTPException(status_code=400, detail="kept_segments cannot be empty.")

    try:
        result = await bridge_manager.execute_command(
            "create_cut_timeline",
            payload=req.model_dump(),
            timeout_sec=120.0,
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {"status": "ok", **result}


# ---------------------------------------------------------------------------
# Phase 2: Local mlx-whisper Transcription & OGraf Pop-Up Captions
# ---------------------------------------------------------------------------


@router.post("/captions/transcribe", response_model=CaptionTranscribeResponse)
async def transcribe_captions(req: CaptionTranscribeRequest) -> CaptionTranscribeResponse:
    """Transcribe active Resolve timeline clips or a local file with mlx-whisper and chunk into cues."""
    if _heavy_job_lock.locked():
        raise HTTPException(status_code=409, detail="Another heavy job is currently running.")

    async with _heavy_job_lock:
        job_id = uuid.uuid4().hex[:12]
        job_dir = TEMP_ROOT / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            if req.source_mode == "resolve_timeline":
                return await _transcribe_resolve_timeline(job_id, job_dir, req)
            return await _transcribe_single_file(job_id, job_dir, req)
        except InsufficientMemoryError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except WhisperUnavailableError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        finally:
            cleanup_job_dir(job_dir)


async def _transcribe_resolve_timeline(
    job_id: str,
    job_dir: Path,
    req: CaptionTranscribeRequest,
) -> CaptionTranscribeResponse:
    """Transcribe each clip on Track V1 in timeline order using its timeline offset."""
    try:
        raw_snap = await bridge_manager.execute_command("get_timeline_snapshot", timeout_sec=30.0)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    snapshot = TimelineSnapshot.model_validate(raw_snap)
    if not snapshot.items:
        raise HTTPException(status_code=400, detail="Active Resolve timeline has no video clips on V1.")

    all_words: list[WordTiming] = []
    resolved_key = req.model_key
    model_repo = SUPPORTED_WHISPER_MODELS[req.model_key]
    detected_lang = req.language or "en"
    warning: str | None = None
    total_duration_sec = 0.0

    for clip in snapshot.items:
        if not clip.file_path:
            continue
        clip_fps = clip.clip_fps if clip.clip_fps > 0 else (snapshot.timeline_fps or 24.0)
        src_start_sec = max(0.0, clip.src_start_frame / clip_fps)
        used_frames = max(0, clip.src_end_frame - clip.src_start_frame)
        if used_frames <= 0:
            continue
        clip_duration_sec = used_frames / clip_fps
        offset_ms = max(0, int(round(clip.tl_start * 1000)))
        wav_path = job_dir / f"asr_clip_{clip.clip_index}.wav"

        try:
            await asyncio.to_thread(
                extract_audio_16k_mono,
                clip.file_path,
                wav_path,
                src_start_sec,
                clip_duration_sec,
            )
            clip_words, resolved_key, model_repo, detected_lang, clip_warn = await asyncio.to_thread(
                transcribe_wav_local,
                wav_path,
                req.model_key,
                req.language,
                offset_ms,
            )
            if clip_warn and not warning:
                warning = clip_warn
            all_words.extend(clip_words)
            total_duration_sec = max(total_duration_sec, clip.tl_end)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            if isinstance(exc, (InsufficientMemoryError, WhisperUnavailableError)):
                raise
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            wav_path.unlink(missing_ok=True)

    cues = chunk_words_into_cues(all_words, req.chunking)
    return CaptionTranscribeResponse(
        job_id=job_id,
        timeline_name=snapshot.timeline_name or "Resolve Timeline",
        model_key=resolved_key,
        model_repo=model_repo,
        language=detected_lang,
        duration_sec=round(total_duration_sec, 3),
        fps=snapshot.timeline_fps or req.fps,
        words=all_words,
        cues=cues,
        warning=warning,
    )


async def _transcribe_single_file(
    job_id: str,
    job_dir: Path,
    req: CaptionTranscribeRequest,
) -> CaptionTranscribeResponse:
    """Transcribe a standalone local media file."""
    if not req.file_path:
        raise HTTPException(status_code=400, detail="file_path is required when source_mode='file'.")

    src_path = Path(req.file_path)
    wav_path = job_dir / "asr_source.wav"
    try:
        await asyncio.to_thread(extract_audio_16k_mono, src_path, wav_path, None, None)
        samples, sr = await asyncio.to_thread(read_wav_float32, wav_path)
        duration_sec = samples.size / float(sr or SAMPLE_RATE_HZ)
        words, resolved_key, model_repo, detected_lang, warning = await asyncio.to_thread(
            transcribe_wav_local,
            wav_path,
            req.model_key,
            req.language,
            0,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        if isinstance(exc, (InsufficientMemoryError, WhisperUnavailableError)):
            raise
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    cues = chunk_words_into_cues(words, req.chunking)
    return CaptionTranscribeResponse(
        job_id=job_id,
        timeline_name=src_path.stem,
        model_key=resolved_key,
        model_repo=model_repo,
        language=detected_lang,
        duration_sec=round(duration_sec, 3),
        fps=req.fps if req.fps > 0 else 24.0,
        words=words,
        cues=cues,
        warning=warning,
    )


@router.post("/captions/rechunk", response_model=CaptionRechunkResponse)
async def rechunk_captions(req: CaptionRechunkRequest) -> CaptionRechunkResponse:
    """Instantly re-group edited word timings into pop-up cues without re-running Whisper."""
    return CaptionRechunkResponse(cues=chunk_words_into_cues(req.words, req.chunking))


@router.post("/captions/apply")
async def apply_captions(req: CaptionApplyRequest) -> dict[str, Any]:
    """Place deterministic SilenceCutPopUp OGraf title clips onto Track V2 in DaVinci Resolve."""
    if not req.cues:
        raise HTTPException(status_code=400, detail="cues cannot be empty.")

    ograf_path = _resolve_ograf_template_path(req.ograf_path)
    base_rgb = hex_to_rgb_floats(req.style.base_color)
    hi_rgb = hex_to_rgb_floats(req.style.highlight_color)
    stroke_rgb = hex_to_rgb_floats(req.style.stroke_color)
    box_rgb = hex_to_rgb_floats(req.style.box_color)

    cue_items = [
        {
            "index": cue.index,
            "start_ms": cue.start_ms,
            "end_ms": max(cue.end_ms, cue.start_ms + 120),
            "caption_payload": build_ograf_caption_payload(cue, req.style),
        }
        for cue in req.cues
    ]

    bridge_payload = {
        "ograf_path": ograf_path,
        "track_index": req.track_index,
        "timeline_fps": req.timeline_fps,
        "style": {
            "font_size": req.style.font_size,
            "base_rgb": list(base_rgb),
            "highlight_rgb": list(hi_rgb),
            "stroke_rgb": list(stroke_rgb),
            "stroke_width": req.style.stroke_width,
            "box_enabled": 1 if req.style.box_enabled else 0,
            "box_rgb": list(box_rgb),
            "y_percent": req.style.y_percent,
            "pop_intensity": req.style.pop_intensity,
            "uppercase": 1 if req.style.uppercase else 0,
        },
        "cues": cue_items,
    }

    try:
        result = await bridge_manager.execute_command(
            "insert_captions",
            payload=bridge_payload,
            timeout_sec=180.0,
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {"status": "ok", **result}
