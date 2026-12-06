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
import importlib.util

from app.config import (
    DEFAULT_GLOSSARY_TERMS,
    DEFAULT_PROOFREAD_MODEL_REPO,
    MIN_AVAILABLE_RAM_MB,
    OGRAF_SOURCE_DIR,
    RESOLVE_OGRAF_DIR,
    SAMPLE_RATE_HZ,
    SUPPORTED_WHISPER_MODELS,
    TEMP_ROOT,
)
from app.core.chunker import (
    align_words_to_audio,
    build_ograf_caption_payload,
    chunk_words_into_cues,
    hex_to_rgb_floats,
    smooth_word_timings,
)
from app.core.ffmpeg_io import (
    apply_asr_speech_clarity_filter,
    assemble_timeline_asr_wav,
    cleanup_job_dir,
    compute_waveform_peaks,
    extract_audio_16k_mono,
    read_wav_float32,
)
from app.core.media_storage import get_persistent_media_root
from app.core.proofread import run_accuracy_stage3
from app.core.silence import (
    SilenceDetectionResult,
    detect_shorts_ai_intervals,
    detect_speech_intervals_detailed,
    map_clip_intervals_to_kept_segments,
)
from app.core.transcribe import (
    InsufficientMemoryError,
    WhisperUnavailableError,
    build_whisper_initial_prompt,
    transcribe_wav_local,
)
from app.models.schemas import (
    CaptionApplyRequest,
    CaptionProofreadRequest,
    CaptionProofreadResponse,
    CaptionRechunkRequest,
    CaptionRechunkResponse,
    CaptionSyncStats,
    CaptionTranscribeRequest,
    CaptionTranscribeResponse,
    KeptSegment,
    PauseDecision,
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

    media_root = get_persistent_media_root()
    return {
        "available_ram_mb": available_mb,
        "total_ram_mb": total_mb,
        "min_required_ram_mb": MIN_AVAILABLE_RAM_MB,
        "memory_ok": available_mb >= MIN_AVAILABLE_RAM_MB,
        "temp_free_gb": temp_free_gb,
        "temp_root": str(TEMP_ROOT),
        "media_root": str(media_root),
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
    timeline_offset_ms: int = 0,
) -> tuple[float, SilenceDetectionResult, list[float], str, str | None, list[WordTiming]]:
    """Extract WAV to /tmp and run either Fast VAD+ or Shorts AI (Word-Aligned + Emotion Beat) engine."""
    extract_audio_16k_mono(file_path, wav_path, start_sec=start_sec, duration_sec=duration_sec)
    samples, sr = read_wav_float32(wav_path)
    actual_duration = samples.size / float(sr or SAMPLE_RATE_HZ)
    peaks = compute_waveform_peaks(samples, num_bins=bins_per_clip)

    mode_used = params.mode
    fallback_reason: str | None = None
    words: list[WordTiming] = []

    if params.mode == "shorts_ai":
        try:
            clip_words, _model_key, _repo, _lang, warn = transcribe_wav_local(
                wav_path,
                model_key=params.asr_model_key,
                language=params.language,
                offset_ms=0,
            )
            if clip_words:
                det = detect_shorts_ai_intervals(samples, sr, clip_words, params)
                words = [
                    WordTiming(
                        text=w.text,
                        start_ms=w.start_ms + timeline_offset_ms,
                        end_ms=w.end_ms + timeline_offset_ms,
                        confidence=w.confidence,
                    )
                    for w in clip_words
                ]
                return actual_duration, det, peaks, "shorts_ai", warn, words
            fallback_reason = "No spoken words detected by Whisper; fell back to Fast VAD+."
            mode_used = "vad_fast"
        except (WhisperUnavailableError, InsufficientMemoryError) as exc:
            fallback_reason = f"Shorts AI unavailable ({exc}); automatically ran Fast VAD+."
            mode_used = "vad_fast"

    det = detect_speech_intervals_detailed(samples, sr, params)
    return actual_duration, det, peaks, mode_used, fallback_reason, words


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
        "version": "2.2.0",
        "busy": _heavy_job_lock.locked(),
        "system": get_system_health(),
        "bridge": bridge_manager.status(),
        "whisper_models": SUPPORTED_WHISPER_MODELS,
        "proofread_model": DEFAULT_PROOFREAD_MODEL_REPO,
        "mlx_lm_available": importlib.util.find_spec("mlx_lm") is not None,
        "default_glossary": DEFAULT_GLOSSARY_TERMS,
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
    all_decisions: list[PauseDecision] = []
    all_words: list[WordTiming] = []
    total_duration_sec = 0.0
    total_emotional_beats = 0
    total_breaths_removed = 0
    total_fillers_removed = 0
    effective_floor_db = float(req.params.noise_floor_db)
    mode_used = req.params.mode
    fallback_reason: str | None = None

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
        clip_offset_sec = total_duration_sec

        try:
            actual_dur, det, peaks, clip_mode, clip_fallback, clip_words = await asyncio.to_thread(
                _process_file_audio,
                clip.file_path,
                wav_path,
                req.params,
                src_start_sec,
                clip_duration_sec,
                120,
                int(round(clip_offset_sec * 1000)),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            wav_path.unlink(missing_ok=True)

        mode_used = clip_mode
        if clip_fallback and not fallback_reason:
            fallback_reason = clip_fallback
        effective_floor_db = det.effective_noise_floor_db
        total_emotional_beats += det.emotional_beats_count
        total_breaths_removed += det.breaths_removed_count
        total_fillers_removed += det.fillers_removed_count
        all_words.extend(clip_words)

        for dec in det.pause_decisions:
            all_decisions.append(
                PauseDecision(
                    index=len(all_decisions),
                    start_sec=round(clip_offset_sec + dec.start_sec, 3),
                    end_sec=round(clip_offset_sec + dec.end_sec, 3),
                    duration_sec=dec.duration_sec,
                    action=dec.action,
                    kept_beat_ms=dec.kept_beat_ms,
                    reason=dec.reason,
                    before_text=dec.before_text,
                    after_text=dec.after_text,
                    emotion_score=dec.emotion_score,
                )
            )

        total_duration_sec += clip_duration_sec if actual_dur <= 0 else actual_dur
        combined_peaks.extend(peaks)
        clip_segments = map_clip_intervals_to_kept_segments(
            clip,
            det.intervals,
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
        mode_used=mode_used,
        fallback_reason=fallback_reason,
        effective_noise_floor_db=effective_floor_db,
        pause_decisions=all_decisions,
        emotional_beats_count=total_emotional_beats,
        breaths_removed_count=total_breaths_removed,
        fillers_removed_count=total_fillers_removed,
        words=all_words,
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
        duration_sec, det, peaks, mode_used, fallback_reason, words = await asyncio.to_thread(
            _process_file_audio,
            src_path,
            wav_path,
            req.params,
            None,
            None,
            400,
            0,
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
        for idx, (s, e) in enumerate(det.intervals)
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
        mode_used=mode_used,
        fallback_reason=fallback_reason,
        effective_noise_floor_db=det.effective_noise_floor_db,
        pause_decisions=det.pause_decisions,
        emotional_beats_count=det.emotional_beats_count,
        breaths_removed_count=det.breaths_removed_count,
        fillers_removed_count=det.fillers_removed_count,
        words=words,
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
    """Stitch all Track V1 clips into one WAV and run mlx-whisper ONCE (zero per-clip GPU reloads)."""
    try:
        raw_snap = await bridge_manager.execute_command("get_timeline_snapshot", timeout_sec=30.0)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    snapshot = TimelineSnapshot.model_validate(raw_snap)
    if not snapshot.items:
        raise HTTPException(status_code=400, detail="Active Resolve timeline has no video clips on V1.")

    effective_accuracy = (
        req.accuracy.model_copy(update={"speech_clarity_filter": False, "enable_ai_proofread": False})
        if req.low_power_mode
        else req.accuracy
    )

    stitched_wav_path = job_dir / "asr_timeline_stitched.wav"
    clean_wav_path = job_dir / "asr_timeline_stitched_clean.wav"
    clarity_applied = False
    initial_prompt = (
        None
        if req.low_power_mode
        else build_whisper_initial_prompt(
            topic=effective_accuracy.topic,
            glossary=effective_accuracy.glossary or DEFAULT_GLOSSARY_TERMS,
            reference_script=effective_accuracy.reference_script,
        )
    )

    try:
        stitched_wav, samples, sr, total_duration_sec, clips_stitched = await asyncio.to_thread(
            assemble_timeline_asr_wav,
            snapshot.items,
            stitched_wav_path,
            job_dir,
            snapshot.timeline_fps or req.fps,
        )

        if clips_stitched == 0 or samples.size == 0:
            return CaptionTranscribeResponse(
                job_id=job_id,
                timeline_name=snapshot.timeline_name or "Resolve Timeline",
                model_key=req.model_key,
                model_repo=SUPPORTED_WHISPER_MODELS[req.model_key],
                language=req.language or "en",
                duration_sec=0.0,
                fps=snapshot.timeline_fps or req.fps,
                words=[],
                cues=[],
                single_pass_stitched=True,
                clips_stitched=0,
                low_power_mode=req.low_power_mode,
            )

        # Stage 1: ASR-only speech clarity pre-filter (skipped in Cool / Low-Power mode)
        asr_wav_path = stitched_wav
        if effective_accuracy.speech_clarity_filter:
            asr_wav_path, clarity_applied = await asyncio.to_thread(
                apply_asr_speech_clarity_filter,
                stitched_wav,
                clean_wav_path,
            )

        all_words, resolved_key, model_repo, detected_lang, warning = await asyncio.to_thread(
            transcribe_wav_local,
            asr_wav_path,
            req.model_key,
            req.language,
            0,
            initial_prompt=initial_prompt,
            low_power=req.low_power_mode,
        )
        if req.chunking.voice_sync_smoothing and all_words:
            all_words = align_words_to_audio(all_words, samples, sr, offset_ms=0)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        if isinstance(exc, (InsufficientMemoryError, WhisperUnavailableError)):
            raise
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        stitched_wav_path.unlink(missing_ok=True)
        clean_wav_path.unlink(missing_ok=True)

    # Stage 3: Timestamp-locked Glossary + Script Snap + optional Local AI Proofread (runs after Whisper unloads)
    all_words, accuracy_report = await asyncio.to_thread(
        run_accuracy_stage3,
        all_words,
        effective_accuracy,
        clarity_applied,
        initial_prompt,
    )

    if req.chunking.voice_sync_smoothing:
        all_words, sync_stats = smooth_word_timings(
            all_words, sync_offset_ms=req.chunking.sync_offset_ms
        )
    else:
        sync_stats = CaptionSyncStats()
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
        sync_stats=sync_stats,
        accuracy_report=accuracy_report,
        single_pass_stitched=True,
        clips_stitched=clips_stitched,
        low_power_mode=req.low_power_mode,
    )


async def _transcribe_single_file(
    job_id: str,
    job_dir: Path,
    req: CaptionTranscribeRequest,
) -> CaptionTranscribeResponse:
    """Transcribe a standalone local media file with the 3-Stage Accuracy Pipeline or Cool Mode."""
    if not req.file_path:
        raise HTTPException(status_code=400, detail="file_path is required when source_mode='file'.")

    effective_accuracy = (
        req.accuracy.model_copy(update={"speech_clarity_filter": False, "enable_ai_proofread": False})
        if req.low_power_mode
        else req.accuracy
    )

    src_path = Path(req.file_path)
    wav_path = job_dir / "asr_source.wav"
    clean_wav_path = job_dir / "asr_source_clean.wav"
    clarity_applied = False
    initial_prompt = (
        None
        if req.low_power_mode
        else build_whisper_initial_prompt(
            topic=effective_accuracy.topic,
            glossary=effective_accuracy.glossary or DEFAULT_GLOSSARY_TERMS,
            reference_script=effective_accuracy.reference_script,
        )
    )

    try:
        await asyncio.to_thread(extract_audio_16k_mono, src_path, wav_path, None, None)
        samples, sr = await asyncio.to_thread(read_wav_float32, wav_path)
        duration_sec = samples.size / float(sr or SAMPLE_RATE_HZ)

        asr_wav_path = wav_path
        if effective_accuracy.speech_clarity_filter:
            asr_wav_path, clarity_applied = await asyncio.to_thread(
                apply_asr_speech_clarity_filter,
                wav_path,
                clean_wav_path,
            )

        words, resolved_key, model_repo, detected_lang, warning = await asyncio.to_thread(
            transcribe_wav_local,
            asr_wav_path,
            req.model_key,
            req.language,
            0,
            initial_prompt=initial_prompt,
            low_power=req.low_power_mode,
        )
        if req.chunking.voice_sync_smoothing and words:
            words = align_words_to_audio(words, samples, sr, offset_ms=0)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        if isinstance(exc, (InsufficientMemoryError, WhisperUnavailableError)):
            raise
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        clean_wav_path.unlink(missing_ok=True)

    # Stage 3: Timestamp-locked Glossary + Script Snap + optional Local AI Proofread
    words, accuracy_report = await asyncio.to_thread(
        run_accuracy_stage3,
        words,
        effective_accuracy,
        clarity_applied,
        initial_prompt,
    )

    if req.chunking.voice_sync_smoothing:
        words, sync_stats = smooth_word_timings(
            words, sync_offset_ms=req.chunking.sync_offset_ms
        )
    else:
        sync_stats = CaptionSyncStats()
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
        sync_stats=sync_stats,
        accuracy_report=accuracy_report,
        single_pass_stitched=False,
        clips_stitched=1,
        low_power_mode=req.low_power_mode,
    )


@router.post("/captions/proofread", response_model=CaptionProofreadResponse)
async def proofread_captions(req: CaptionProofreadRequest) -> CaptionProofreadResponse:
    """Run Stage 3 (Glossary + Script Snap + optional Local AI Proofread) on existing words without re-running Whisper."""
    if req.accuracy.enable_ai_proofread:
        if _heavy_job_lock.locked():
            raise HTTPException(status_code=409, detail="Another heavy job is currently running.")
        async with _heavy_job_lock:
            updated_words, report = await asyncio.to_thread(
                run_accuracy_stage3,
                req.words,
                req.accuracy,
                False,
                None,
            )
    else:
        updated_words, report = await asyncio.to_thread(
            run_accuracy_stage3,
            req.words,
            req.accuracy,
            False,
            None,
        )

    if req.chunking.voice_sync_smoothing:
        updated_words, sync_stats = smooth_word_timings(
            updated_words, sync_offset_ms=req.chunking.sync_offset_ms
        )
    else:
        sync_stats = CaptionSyncStats()
    cues = chunk_words_into_cues(updated_words, req.chunking)
    return CaptionProofreadResponse(
        words=updated_words,
        cues=cues,
        sync_stats=sync_stats,
        accuracy_report=report,
    )


@router.post("/captions/rechunk", response_model=CaptionRechunkResponse)
async def rechunk_captions(req: CaptionRechunkRequest) -> CaptionRechunkResponse:
    """Instantly re-group and voice-sync word timings into pop-up cues without re-running Whisper."""
    words = req.words
    if req.chunking.voice_sync_smoothing:
        words, sync_stats = smooth_word_timings(
            words, sync_offset_ms=req.chunking.sync_offset_ms
        )
    else:
        sync_stats = CaptionSyncStats()
    return CaptionRechunkResponse(
        cues=chunk_words_into_cues(words, req.chunking),
        sync_stats=sync_stats,
    )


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
            "caption_payload": build_ograf_caption_payload(
                cue, req.style, timeline_fps=req.timeline_fps
            ),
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
