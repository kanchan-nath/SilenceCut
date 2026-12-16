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
from fastapi.responses import FileResponse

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
from app.version import get_version_info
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
    check_audio_has_signal,
    cleanup_job_dir,
    compute_waveform_peaks,
    extract_audio_16k_mono,
    prepare_asr_audio_16k_mono,
    read_wav_float32,
)
from app.core.media_storage import get_persistent_media_root, get_project_media_dir
from app.core.proofread import run_accuracy_stage3
from app.core.range_scope import fetch_resolve_mark_in_out, resolve_effective_range
from app.core.selective_srt import (
    parse_selective_srt,
    write_caption_pop_sfx_wav,
)
from app.core.silence import (
    SilenceDetectionResult,
    detect_shorts_ai_intervals,
    detect_speech_intervals_detailed,
    map_clip_intervals_to_kept_segments,
)
from app.core.timeline_asr import transcribe_resolve_audio_track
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
    CaptionSfxStyle,
    CaptionSyncStats,
    CaptionTranscribeRequest,
    CaptionTranscribeResponse,
    CloseGapsRequest,
    KeptSegment,
    MarkInOutResponse,
    PauseDecision,
    SelectiveSrtParseRequest,
    SelectiveSrtParseResponse,
    SilenceAnalyzeRequest,
    SilenceAnalyzeResponse,
    SilenceApplyRequest,
    TimelineSnapshot,
    TimelineTranscribeRequest,
    TimelineTranscribeResponse,
    TimelineTranscribeWord,
    WordTiming,
)

router = APIRouter(prefix="/api", tags=["silencecut"])

# Hardware rule (ARCHITECTURE.md): serialize heavy DSP/ML jobs to protect M2 16 GB RAM.
_heavy_job_lock = asyncio.Lock()
_MLX_LM_AVAILABLE = importlib.util.find_spec("mlx_lm") is not None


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
    ver = get_version_info()
    return {
        "status": "ok",
        "service": "SilenceCut",
        "version": ver["version"],
        "version_updated_at": ver["updated_at"],
        "version_summary": ver["summary"],
        "busy": _heavy_job_lock.locked(),
        "system": get_system_health(),
        "bridge": bridge_manager.status(),
        "whisper_models": SUPPORTED_WHISPER_MODELS,
        "proofread_model": DEFAULT_PROOFREAD_MODEL_REPO,
        "mlx_lm_available": _MLX_LM_AVAILABLE,
        "default_glossary": DEFAULT_GLOSSARY_TERMS,
    }


@router.get("/resolve/mark-in-out", response_model=MarkInOutResponse)
async def get_resolve_mark_in_out() -> MarkInOutResponse:
    """Fetch active Resolve timeline Mark In/Out bounds, track counts, and playhead."""
    if not bridge_manager.is_connected():
        return MarkInOutResponse(connected=False)
    try:
        raw = await fetch_resolve_mark_in_out(bridge_manager, timeout_sec=15.0)
    except BridgeUnavailableError:
        return MarkInOutResponse(connected=False)
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return MarkInOutResponse(
        connected=True,
        project_name=str(raw.get("project_name") or ""),
        timeline_name=str(raw.get("timeline_name") or ""),
        timeline_fps=float(raw.get("timeline_fps") or 24.0),
        duration_sec=float(raw.get("duration_sec") or 0.0),
        video_track_count=max(1, int(raw.get("video_track_count") or 1)),
        audio_track_count=max(1, int(raw.get("audio_track_count") or 1)),
        has_mark_in_out=bool(raw.get("has_mark_in_out", False)),
        mark_in_sec=(float(raw["mark_in_sec"]) if raw.get("mark_in_sec") is not None else None),
        mark_out_sec=(float(raw["mark_out_sec"]) if raw.get("mark_out_sec") is not None else None),
        mark_duration_sec=(float(raw["mark_duration_sec"]) if raw.get("mark_duration_sec") is not None else None),
        playhead_sec=float(raw.get("playhead_sec") or 0.0),
    )


@router.get("/timeline/snapshot", response_model=TimelineSnapshot)
async def get_timeline_snapshot() -> TimelineSnapshot:
    """Fetch the active DaVinci Resolve timeline video + audio clip lists via the Lua/OFX bridge."""
    try:
        raw = await bridge_manager.execute_command("get_timeline_snapshot", timeout_sec=30.0)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if isinstance(raw, dict) and "audio_items" not in raw:
        try:
            audio_raw = await bridge_manager.execute_command(
                "get_all_audio_tracks_snapshot", timeout_sec=20.0
            )
            flattened: list[dict[str, Any]] = []
            for track in (audio_raw.get("tracks") or []):
                t_idx = int(track.get("track_index") or 1)
                for item in (track.get("items") or []):
                    flattened.append({"track_index": t_idx, **item})
            raw = {
                **raw,
                "audio_track_count": int(audio_raw.get("audio_track_count") or 0),
                "audio_items": flattened,
            }
        except (BridgeUnavailableError, BridgeExecutionError):
            pass

    return TimelineSnapshot.model_validate(raw)


@router.post("/timeline/duplicate")
async def duplicate_active_timeline(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fork the active DaVinci Resolve timeline non-destructively before applying edits."""
    body = payload or {}
    try:
        result = await bridge_manager.execute_command(
            "duplicate_timeline",
            payload={
                "new_timeline_name": body.get("new_timeline_name"),
                "suffix": body.get("suffix", "VS"),
            },
            timeout_sec=30.0,
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"status": "ok", **result}


@router.get("/timeline/inspect")
async def inspect_full_timeline() -> dict[str, Any]:
    """Return all video tracks (V1..Vn), all audio tracks (A1..An), markers, and project timelines."""
    try:
        raw = await bridge_manager.execute_command("get_full_timeline_inspect", timeout_sec=30.0)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"status": "ok", **raw}


@router.post("/transcribe", response_model=TimelineTranscribeResponse)
async def transcribe_timeline_audio(req: TimelineTranscribeRequest) -> TimelineTranscribeResponse:
    """Transcribe full Audio Track 1 (or requested track) across the active Resolve timeline."""
    if _heavy_job_lock.locked():
        raise HTTPException(status_code=409, detail="Another heavy job is currently running.")

    async with _heavy_job_lock:
        asr = await transcribe_resolve_audio_track(
            audio_track_index=req.audio_track_index,
            model_key=req.model_key,
            language=req.language,
            low_power_mode=req.low_power_mode,
        )
        return TimelineTranscribeResponse(
            text=asr.text,
            words=[
                TimelineTranscribeWord(word=w.word, start=w.start, end=w.end)
                for w in asr.words
            ],
            duration_sec=asr.duration_sec,
            language=asr.language,
            audio_track_index=asr.audio_track_index,
            timeline_name=asr.timeline_name,
            clips_transcribed=asr.clips_transcribed,
            model_key=asr.model_key,
            warnings=asr.warnings,
        )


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
    """Analyze clips on the chosen Resolve video track, optionally scoped to Mark In/Out."""
    try:
        raw_snap = await bridge_manager.execute_command(
            "get_timeline_snapshot",
            payload={"track_index": req.track_index},
            timeout_sec=30.0,
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    snapshot = TimelineSnapshot.model_validate(raw_snap)
    if not snapshot.items:
        raise HTTPException(
            status_code=400,
            detail=f"Active Resolve timeline has no video clips on Track V{req.track_index}.",
        )

    tl_max_end = max((c.tl_end for c in snapshot.items), default=0.0)
    try:
        range_in, range_out = resolve_effective_range(
            req.use_mark_in_out,
            req.mark_in_sec,
            req.mark_out_sec,
            snapshot_mark_in=snapshot.mark_in_sec,
            snapshot_mark_out=snapshot.mark_out_sec,
            timeline_duration_sec=tl_max_end if tl_max_end > 0 else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    scoped = range_in is not None and range_out is not None

    def _make_preserved_segment(clip, rel_start_sec: float, rel_end_sec: float, clip_fps: float) -> KeptSegment | None:
        sf = clip.src_start_frame + int(round(rel_start_sec * clip_fps))
        ef = min(clip.src_end_frame, clip.src_start_frame + int(round(rel_end_sec * clip_fps)))
        if ef <= sf:
            return None
        return KeptSegment(
            index=len(kept_segments),
            clip_index=clip.clip_index,
            media_pool_item_id=clip.media_pool_item_id,
            name=clip.name,
            file_path=clip.file_path,
            start_sec=round(clip.tl_start + rel_start_sec, 4),
            end_sec=round(clip.tl_start + rel_end_sec, 4),
            start_frame=sf,
            end_frame=ef,
            clip_fps=clip_fps,
        )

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

        if scoped:
            assert range_in is not None and range_out is not None
            if clip.tl_end <= range_in or clip.tl_start >= range_out:
                if req.preserve_outside_range:
                    seg = _make_preserved_segment(clip, 0.0, clip_duration_sec, clip_fps)
                    if seg is not None:
                        kept_segments.append(seg)
                        total_duration_sec += clip_duration_sec
                continue

            ov_start = max(clip.tl_start, range_in)
            ov_end = min(clip.tl_end, range_out)
            rel_ov_start = max(0.0, ov_start - clip.tl_start)
            rel_ov_end = min(clip_duration_sec, ov_end - clip.tl_start)
            sub_dur = max(0.0, rel_ov_end - rel_ov_start)
            if sub_dur <= 0.01:
                continue

            if req.preserve_outside_range and rel_ov_start > 0.01:
                lead_seg = _make_preserved_segment(clip, 0.0, rel_ov_start, clip_fps)
                if lead_seg is not None:
                    kept_segments.append(lead_seg)
                    total_duration_sec += rel_ov_start

            sub_src_start_frame = clip.src_start_frame + int(round(rel_ov_start * clip_fps))
            sub_src_end_frame = min(clip.src_end_frame, clip.src_start_frame + int(round(rel_ov_end * clip_fps)))
            sub_clip = clip.model_copy(
                update={
                    "tl_start": ov_start,
                    "tl_end": ov_end,
                    "src_start_frame": sub_src_start_frame,
                    "src_end_frame": sub_src_end_frame,
                }
            )
            extract_src_sec = src_start_sec + rel_ov_start
            extract_dur_sec = sub_dur
            clip_offset_sec = ov_start
        else:
            sub_clip = clip
            extract_src_sec = src_start_sec
            extract_dur_sec = clip_duration_sec
            clip_offset_sec = total_duration_sec

        wav_path = job_dir / f"clip_{clip.clip_index}.wav"
        try:
            actual_dur, det, peaks, clip_mode, clip_fallback, clip_words = await asyncio.to_thread(
                _process_file_audio,
                clip.file_path,
                wav_path,
                req.params,
                extract_src_sec,
                extract_dur_sec,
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

        total_duration_sec += extract_dur_sec if actual_dur <= 0 else actual_dur
        combined_peaks.extend(peaks)
        clip_segments = map_clip_intervals_to_kept_segments(
            sub_clip,
            det.intervals,
            start_index=len(kept_segments),
        )
        kept_segments.extend(clip_segments)

        if scoped and req.preserve_outside_range and rel_ov_end < clip_duration_sec - 0.01:
            trail_seg = _make_preserved_segment(clip, rel_ov_end, clip_duration_sec, clip_fps)
            if trail_seg is not None:
                kept_segments.append(trail_seg)
                total_duration_sec += clip_duration_sec - rel_ov_end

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
        scoped_to_mark_in_out=scoped,
        mark_in_sec=range_in,
        mark_out_sec=range_out,
        preserve_outside_range=req.preserve_outside_range,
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


@router.post("/silence/close-gaps")
async def close_timeline_gaps(req: CloseGapsRequest | None = None) -> dict[str, Any]:
    """Close empty gaps on the chosen video/audio tracks, optionally scoped to Mark In/Out."""
    cfg = req or CloseGapsRequest()
    try:
        result = await bridge_manager.execute_command(
            "close_timeline_gaps",
            payload={
                "videoTrackIndex": cfg.video_track_index,
                "audioTrackIndex": cfg.audio_track_index,
                "useMarkInOut": cfg.use_mark_in_out,
                "markInSec": cfg.mark_in_sec,
                "markOutSec": cfg.mark_out_sec,
            },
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
    """AutoSubs-grade Resolve timeline transcription.

    Primary path: asks DaVinci Resolve to render an audio-only WAV of the active timeline
    (capturing 1.25x/1.5x retimed clips, separate A1/A2 dialogue tracks, compound clips,
    and timeline audio FX with 100% WYSIWYG timestamp accuracy).
    Fallback path: stitches A1 audio clips (or V1 clips if A1 is empty) via FFmpeg.
    """
    effective_accuracy = (
        req.accuracy.model_copy(update={"speech_clarity_filter": False, "enable_ai_proofread": False})
        if req.low_power_mode
        else req.accuracy
    )

    stitched_wav_path = job_dir / "asr_timeline_stitched.wav"
    norm_wav_path = job_dir / "asr_timeline_norm.wav"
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

    timeline_name = "Resolve Timeline"
    timeline_fps = req.fps if req.fps > 0 else 24.0
    clips_stitched = 0
    exported_audio_path: Path | None = None
    used_native_export = False

    export_offset_ms = 0
    # 1. Primary AutoSubs-style path: native Resolve Audio-Only WAV Export
    try:
        export_payload: dict[str, Any] = {
            "outputDir": str(job_dir),
            "customName": "resolve_timeline_audio",
        }
        if req.audio_track_index > 0:
            export_payload["audioTrackIndex"] = req.audio_track_index
        if req.use_mark_in_out:
            export_payload["useMarkInOut"] = True
            if req.mark_in_sec is not None:
                export_payload["markInSec"] = req.mark_in_sec
            if req.mark_out_sec is not None:
                export_payload["markOutSec"] = req.mark_out_sec
        export_res = await bridge_manager.execute_command(
            "export_timeline_audio",
            payload=export_payload,
            timeout_sec=300.0,
        )
        if isinstance(export_res, dict):
            timeline_name = str(export_res.get("timeline_name") or timeline_name)
            exp_fps = float(export_res.get("timeline_fps") or 0.0)
            if exp_fps > 0:
                timeline_fps = exp_fps
            export_offset_sec = float(export_res.get("export_offset_sec") or 0.0)
            if export_offset_sec > 0:
                export_offset_ms = int(round(export_offset_sec * 1000))
            raw_wav = Path(str(export_res.get("wav_path") or ""))
            if raw_wav.is_file() and raw_wav.stat().st_size > 44:
                exported_audio_path = raw_wav
            else:
                matches = sorted(job_dir.glob("resolve_timeline_audio*.wav"))
                if matches and matches[0].stat().st_size > 44:
                    exported_audio_path = matches[0]
            if exported_audio_path is not None:
                used_native_export = True
                clips_stitched = 1
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError:
        # Older SilenceCut.lua or Deliver unavailable — fall back cleanly to snapshot stitching
        exported_audio_path = None

    try:
        if used_native_export and exported_audio_path is not None:
            try:
                stitched_wav, _norm_ok = await asyncio.to_thread(
                    prepare_asr_audio_16k_mono,
                    exported_audio_path,
                    stitched_wav_path,
                    True,
                )
            finally:
                exported_audio_path.unlink(missing_ok=True)
            samples, sr = await asyncio.to_thread(read_wav_float32, stitched_wav)
            total_duration_sec = samples.size / float(sr or SAMPLE_RATE_HZ)
        else:
            # 2. Fallback path: prefer A1 / audio_items over V1 so separate mic tracks work
            try:
                raw_snap = await bridge_manager.execute_command(
                    "get_timeline_snapshot", timeout_sec=30.0
                )
            except BridgeUnavailableError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except BridgeExecutionError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

            snapshot = TimelineSnapshot.model_validate(raw_snap)
            timeline_name = snapshot.timeline_name or timeline_name
            if snapshot.timeline_fps and snapshot.timeline_fps > 0:
                timeline_fps = snapshot.timeline_fps

            a1_items = [c for c in snapshot.audio_items if c.track_index == 1 and c.file_path]
            all_audio_items = [c for c in snapshot.audio_items if c.file_path]
            target_clips = a1_items or all_audio_items or snapshot.items
            if not target_clips:
                raise HTTPException(
                    status_code=400,
                    detail="Active Resolve timeline has no audio or video clips to transcribe.",
                )

            raw_stitched, samples, sr, total_duration_sec, clips_stitched = await asyncio.to_thread(
                assemble_timeline_asr_wav,
                target_clips,
                stitched_wav_path,
                job_dir,
                timeline_fps,
            )
            if clips_stitched == 0 or samples.size == 0:
                return CaptionTranscribeResponse(
                    job_id=job_id,
                    timeline_name=timeline_name,
                    model_key=req.model_key,
                    model_repo=SUPPORTED_WHISPER_MODELS[req.model_key],
                    language=req.language or "en",
                    duration_sec=0.0,
                    fps=timeline_fps,
                    words=[],
                    cues=[],
                    single_pass_stitched=True,
                    clips_stitched=0,
                    low_power_mode=req.low_power_mode,
                )
            try:
                stitched_wav, _norm_ok = await asyncio.to_thread(
                    prepare_asr_audio_16k_mono,
                    raw_stitched,
                    norm_wav_path,
                    True,
                )
                samples, sr = await asyncio.to_thread(read_wav_float32, stitched_wav)
            except (FileNotFoundError, RuntimeError):
                stitched_wav = raw_stitched

        # Silence energy guard: never feed muted/silent audio into Whisper (prevents "Thank you." loops)
        has_signal, _peak, max_rms_db = await asyncio.to_thread(
            check_audio_has_signal, samples, sr
        )
        if not has_signal:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"No audible speech detected in timeline audio (peak RMS {max_rms_db:.1f} dBFS — "
                    "audio appears silent or muted). Unmute your dialogue track in DaVinci Resolve and try again."
                ),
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
            export_offset_ms,
            initial_prompt=initial_prompt,
            low_power=req.low_power_mode,
        )
        if req.chunking.voice_sync_smoothing and all_words:
            all_words = await asyncio.to_thread(
                align_words_to_audio, all_words, samples, sr, export_offset_ms
            )
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        if isinstance(exc, (InsufficientMemoryError, WhisperUnavailableError)):
            raise
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        stitched_wav_path.unlink(missing_ok=True)
        norm_wav_path.unlink(missing_ok=True)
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
        all_words, sync_stats = await asyncio.to_thread(
            smooth_word_timings, all_words, req.chunking.sync_offset_ms
        )
    else:
        sync_stats = CaptionSyncStats()
    cues = await asyncio.to_thread(chunk_words_into_cues, all_words, req.chunking)
    return CaptionTranscribeResponse(
        job_id=job_id,
        timeline_name=timeline_name,
        model_key=resolved_key,
        model_repo=model_repo,
        language=detected_lang,
        duration_sec=round(total_duration_sec, 3),
        fps=timeline_fps,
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
    norm_wav_path = job_dir / "asr_source_norm.wav"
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

        has_signal, _peak, max_rms_db = await asyncio.to_thread(
            check_audio_has_signal, samples, sr
        )
        if not has_signal:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"No audible speech detected in {src_path.name} (peak RMS {max_rms_db:.1f} dBFS — "
                    "audio appears silent or muted)."
                ),
            )

        # Lightweight dynamic normalization for quiet/unclear voices (fast even in Cool Mode)
        asr_wav_path = wav_path
        try:
            asr_wav_path, _norm_ok = await asyncio.to_thread(
                prepare_asr_audio_16k_mono,
                wav_path,
                norm_wav_path,
                True,
            )
        except (FileNotFoundError, RuntimeError):
            asr_wav_path = wav_path

        if effective_accuracy.speech_clarity_filter:
            asr_wav_path, clarity_applied = await asyncio.to_thread(
                apply_asr_speech_clarity_filter,
                asr_wav_path,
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
            words = await asyncio.to_thread(
                align_words_to_audio, words, samples, sr, 0
            )
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        if isinstance(exc, (InsufficientMemoryError, WhisperUnavailableError)):
            raise
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        norm_wav_path.unlink(missing_ok=True)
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
        words, sync_stats = await asyncio.to_thread(
            smooth_word_timings, words, req.chunking.sync_offset_ms
        )
    else:
        sync_stats = CaptionSyncStats()
    cues = await asyncio.to_thread(chunk_words_into_cues, words, req.chunking)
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


@router.post("/captions/parse-selective-srt", response_model=SelectiveSrtParseResponse)
async def parse_selective_srt_endpoint(
    req: SelectiveSrtParseRequest,
) -> SelectiveSrtParseResponse:
    """Parse sparse/selective SRT cues (from Claude or custom .srt) with character-weighted word timing."""
    try:
        parsed = parse_selective_srt(
            req.srt_text,
            sync_offset_ms=req.sync_offset_ms,
            min_cue_ms=req.min_cue_ms,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return SelectiveSrtParseResponse(
        cues=parsed.cues,
        words=parsed.words,
        total_cues=len(parsed.cues),
        total_words=len(parsed.words),
        span_start_ms=parsed.span_start_ms,
        span_end_ms=parsed.span_end_ms,
        warnings=parsed.warnings,
    )


@router.get("/captions/sfx-preview/{sfx_style}")
async def preview_caption_pop_sfx(
    sfx_style: CaptionSfxStyle, volume_db: float = -12.0
) -> FileResponse:
    """Synthesize and stream a short 48 kHz Pop SFX preview WAV for browser auditioning."""
    clamped_vol = max(-30.0, min(0.0, float(volume_db)))
    preview_dir = TEMP_ROOT / "_caption_sfx_preview"
    wav_path = preview_dir / f"caption_{sfx_style}_{int(round(abs(clamped_vol)))}db.wav"
    await asyncio.to_thread(
        write_caption_pop_sfx_wav,
        wav_path,
        sfx_style,
        volume_db=clamped_vol,
    )
    return FileResponse(str(wav_path), media_type="audio/wav")


@router.post("/captions/apply")
async def apply_captions(req: CaptionApplyRequest) -> dict[str, Any]:
    """Place deterministic SilenceCutPopUp OGraf title clips onto Track V1-V16 (+ optional Pop SFX)."""
    if not req.cues:
        raise HTTPException(status_code=400, detail="cues cannot be empty.")

    target_cues = list(req.cues)
    if req.use_mark_in_out:
        snap_in = snap_out = None
        if req.mark_in_sec is None or req.mark_out_sec is None:
            try:
                mio = await fetch_resolve_mark_in_out(bridge_manager, timeout_sec=15.0)
                snap_in = mio.get("mark_in_sec")
                snap_out = mio.get("mark_out_sec")
            except (BridgeUnavailableError, BridgeExecutionError):
                pass
        try:
            r_in, r_out = resolve_effective_range(
                True, req.mark_in_sec, req.mark_out_sec, snapshot_mark_in=snap_in, snapshot_mark_out=snap_out
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        assert r_in is not None and r_out is not None
        in_ms = int(round(r_in * 1000))
        out_ms = int(round(r_out * 1000))
        target_cues = [c for c in target_cues if in_ms <= c.start_ms <= out_ms]
        if not target_cues:
            raise HTTPException(
                status_code=400,
                detail=f"No caption cues fall inside Mark In/Out ({r_in:.2f}s–{r_out:.2f}s).",
            )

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
        for cue in target_cues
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

    sfx_summary: dict[str, Any] = {}
    if req.enable_pop_sfx:
        sfx_dir = get_project_media_dir("caption_sfx", "pop")
        wav_name = f"SilenceCut_CaptionPop_{req.sfx_style}_{int(round(abs(req.sfx_volume_db)))}db.wav"
        wav_path, dur_ms = await asyncio.to_thread(
            write_caption_pop_sfx_wav,
            sfx_dir / wav_name,
            req.sfx_style,
            volume_db=req.sfx_volume_db,
        )
        dur_frames = max(2, int(round((dur_ms / 1000.0) * req.timeline_fps)))
        sfx_clips = [
            {
                "filePath": str(wav_path.resolve()),
                "trackIndex": req.sfx_track_index,
                "offsetSec": round(max(0.0, cue.start_ms / 1000.0), 4),
                "durationFrames": dur_frames,
                "durationMs": dur_ms,
                "category": "pop",
                "label": f"Caption Pop #{cue.index + 1}",
            }
            for cue in target_cues
        ]
        try:
            sfx_res = await bridge_manager.execute_command(
                "apply_sfx",
                payload={
                    "binName": "SilenceCut_CaptionSFX",
                    "timelineFps": req.timeline_fps,
                    "clips": sfx_clips,
                },
                timeout_sec=180.0,
            )
            sfx_summary = {
                "placed_sfx_clips": sfx_res.get("placed_clips", len(sfx_clips)),
                "sfx_track_index": req.sfx_track_index,
                "sfx_style": req.sfx_style,
            }
        except (BridgeUnavailableError, BridgeExecutionError) as exc:
            sfx_summary = {
                "placed_sfx_clips": 0,
                "sfx_track_index": req.sfx_track_index,
                "sfx_warning": f"Captions placed, but Pop SFX failed: {exc}",
            }

    return {"status": "ok", **result, **sfx_summary}
