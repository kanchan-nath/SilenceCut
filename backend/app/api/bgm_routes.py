"""FastAPI routes for Phase 6 (Tab 4) Auto-BGM upload, peak-sync planning, AI Multi-Cue Scene Director, local generation, mixing, and Resolve export."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.bgm_analyzer import (
    BgmAnalysisResult,
    analyze_bgm_track,
    decode_bgm_to_48k_stereo_wav,
)
from app.core.bgm_arranger import plan_bgm_arrangement
from app.core.bgm_director import (
    generate_cue_sheet_from_srt,
    parse_and_validate_cue_sheet,
)
from app.core.bgm_generator import (
    generate_scene_audio,
    get_available_engines,
)
from app.core.bgm_mixer import render_multicue_bgm, render_synced_bgm
from app.core.bgm_schemas import (
    BgmCueSheet,
    BgmDirectRequest,
    BgmDirectResponse,
    BgmEngineInfo,
    BgmEnginesResponse,
    BgmGenerateSceneRequest,
    BgmGenerateSceneResponse,
    BgmMultiCueRenderRequest,
    BgmMultiCueRenderResponse,
    BgmPlanRequest,
    BgmPlanResponse,
    BgmRenderRequest,
    BgmRenderResponse,
    BgmUploadResponse,
)
from app.core.media_storage import find_job_media_file, get_project_media_dir
from app.core.range_scope import resolve_effective_range

router = APIRouter(prefix="/api/bgm", tags=["bgm"])

ALLOWED_BGM_EXTENSIONS = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}
_ANALYSIS_CACHE: dict[str, BgmAnalysisResult] = {}
_SCENE_AUDIO_INDEX: dict[tuple[str, str], Path] = {}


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


async def _resolve_timeline_bounds() -> tuple[float | None, list[dict[str, float]], list[float], float | None, float | None]:
    """Query active Resolve timeline V1 end duration, speech intervals, cut boundaries, and Mark In/Out."""
    if not bridge_manager.is_connected():
        return None, [], [], None, None
    try:
        snapshot = await bridge_manager.execute_command("get_timeline_snapshot", {}, timeout_sec=10.0)
    except (BridgeUnavailableError, BridgeExecutionError):
        return None, [], [], None, None

    items = snapshot.get("items") or []
    max_end = 0.0
    speech: list[dict[str, float]] = []
    cuts: list[float] = []
    for idx, item in enumerate(items):
        tl_start = float(item.get("tl_start") or 0.0)
        tl_end = float(item.get("tl_end") or 0.0)
        if tl_end > max_end:
            max_end = tl_end
        if tl_end > tl_start:
            speech.append({"start_sec": round(tl_start, 3), "end_sec": round(tl_end, 3)})
        if idx < len(items) - 1 and tl_end > 0.2:
            cuts.append(round(tl_end, 3))
    has_mark = bool(snapshot.get("has_mark_in_out"))
    snap_in = float(snapshot["mark_in_sec"]) if has_mark and snapshot.get("mark_in_sec") is not None else None
    snap_out = float(snapshot["mark_out_sec"]) if has_mark and snapshot.get("mark_out_sec") is not None else None
    return (round(max_end, 4) if max_end > 0.5 else None), speech, cuts, snap_in, snap_out


def _shift_intervals_to_range(intervals: list, r_in: float, r_out: float) -> list:
    from app.core.sfx_schemas import TimeInterval
    shifted = []
    for iv in intervals:
        s = max(float(iv.start_sec), r_in)
        e = min(float(iv.end_sec), r_out)
        if e > s:
            shifted.append(TimeInterval(start_sec=round(s - r_in, 3), end_sec=round(e - r_in, 3)))
    return shifted


async def _dispatch_bgm_to_resolve(
    resolve_payload: dict,
    rendered_bgm_path: str,
    bin_name: str,
    timeline_fps: float,
    track_index: int,
    timeline_start_frame: int,
    duration_frames: int,
    duration_sec: float,
) -> dict:
    """Send rendered Track A4 WAV to DaVinci Resolve with automatic apply_sfx fallback."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )
    try:
        return await bridge_manager.execute_command("apply_bgm", resolve_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        if "Unsupported bridge action: apply_bgm" in str(exc):
            fallback_payload = {
                "binName": bin_name,
                "timelineFps": timeline_fps,
                "clips": [
                    {
                        "filePath": rendered_bgm_path,
                        "trackIndex": track_index,
                        "recordFrame": timeline_start_frame,
                        "offsetSec": 0.0,
                        "durationFrames": duration_frames,
                        "durationMs": int(round(duration_sec * 1000.0)),
                        "category": "ambient",
                        "label": "SilenceCut_BGM_TrackA4",
                    }
                ],
            }
            try:
                bridge_result = await bridge_manager.execute_command("apply_sfx", fallback_payload)
                bridge_result["fallback_used"] = "apply_sfx"
                return bridge_result
            except BridgeExecutionError as fallback_exc:
                raise HTTPException(status_code=502, detail=str(fallback_exc)) from fallback_exc
        raise HTTPException(status_code=502, detail=str(exc)) from exc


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
    bgm_dir = get_project_media_dir("bgm", resolved_job_id)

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
    """Generate a peak-synced, bar-quantized BGM arrangement clamped to the exact video timeline or Mark In/Out range."""
    analysis = _get_or_analyze(payload.bgm_id, payload.raw_wav_path)

    effective_duration = payload.timeline_duration_sec
    speech_intervals = list(payload.speech_intervals)
    sfx_timestamps = list(payload.sfx_timestamps_sec)
    snap_in, snap_out = None, None

    if (payload.clamp_to_timeline or payload.use_mark_in_out) and bridge_manager.is_connected():
        tl_dur, tl_speech, tl_cuts, snap_in, snap_out = await _resolve_timeline_bounds()
        if payload.clamp_to_timeline and tl_dur is not None:
            effective_duration = tl_dur
        if not speech_intervals and tl_speech:
            from app.core.sfx_schemas import TimeInterval

            speech_intervals = [TimeInterval(**iv) for iv in tl_speech]
        if not sfx_timestamps and tl_cuts:
            sfx_timestamps = tl_cuts

    try:
        r_in, r_out = resolve_effective_range(
            payload.use_mark_in_out, payload.mark_in_sec, payload.mark_out_sec, snap_in, snap_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if r_in is not None and r_out is not None:
        effective_duration = round(r_out - r_in, 4)
        speech_intervals = _shift_intervals_to_range(speech_intervals, r_in, r_out)
        sfx_timestamps = [round(t - r_in, 3) for t in sfx_timestamps if r_in <= t <= r_out]

    segments, sync_anchors, energy_tl, duck_curve, markers = plan_bgm_arrangement(
        analysis=analysis,
        timeline_duration_sec=effective_duration,
        speech_intervals=speech_intervals,
        sfx_timestamps_sec=sfx_timestamps,
        manual_anchors=payload.manual_anchors,
        settings=payload.settings,
        timeline_fps=payload.timeline_fps,
    )
    return BgmPlanResponse(
        job_id=payload.job_id,
        bgm_id=payload.bgm_id,
        bpm=analysis.bpm,
        timeline_duration_sec=effective_duration,
        segments=segments,
        sync_anchors=sync_anchors,
        energy_curve_timeline=energy_tl,
        duck_gain_db_curve=duck_curve,
        curve_hop_sec=analysis.energy_hop_sec,
        markers=markers,
    )


@router.post("/render", response_model=BgmRenderResponse)
async def render_bgm_job(payload: BgmRenderRequest) -> BgmRenderResponse:
    """Render the chunk-leveled, ducked, vocal-pocket-EQ'd BGM WAV and optionally apply to Track A4."""
    effective_duration = payload.timeline_duration_sec
    speech_intervals = list(payload.speech_intervals)
    sfx_timestamps = list(payload.sfx_timestamps_sec)
    snap_in, snap_out = None, None

    if (payload.clamp_to_timeline or payload.use_mark_in_out) and bridge_manager.is_connected():
        tl_dur, tl_speech, tl_cuts, snap_in, snap_out = await _resolve_timeline_bounds()
        if payload.clamp_to_timeline and tl_dur is not None:
            effective_duration = min(effective_duration, tl_dur) if effective_duration > tl_dur else tl_dur
        if not speech_intervals and tl_speech:
            from app.core.sfx_schemas import TimeInterval

            speech_intervals = [TimeInterval(**iv) for iv in tl_speech]
        if not sfx_timestamps and tl_cuts:
            sfx_timestamps = tl_cuts

    try:
        r_in, r_out = resolve_effective_range(
            payload.use_mark_in_out, payload.mark_in_sec, payload.mark_out_sec, snap_in, snap_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    offset_sec = 0.0
    if r_in is not None and r_out is not None:
        effective_duration = round(r_out - r_in, 4)
        offset_sec = r_in
        speech_intervals = _shift_intervals_to_range(speech_intervals, r_in, r_out)
        sfx_timestamps = [round(t - r_in, 3) for t in sfx_timestamps if r_in <= t <= r_out]

    bgm_dir = get_project_media_dir("bgm", payload.job_id)
    try:
        result = render_synced_bgm(
            raw_wav_path=payload.raw_wav_path,
            out_dir=bgm_dir,
            segments=payload.segments,
            timeline_duration_sec=effective_duration,
            speech_intervals=speech_intervals,
            sfx_timestamps_sec=sfx_timestamps,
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
        "offsetSec": offset_sec,
        "durationFrames": duration_frames,
        "durationMs": int(round(duration_sec * 1000.0)),
        "markers": [m.model_dump() for m in payload.markers] if payload.add_markers else [],
        "useMarkInOut": payload.use_mark_in_out,
        "markInSec": r_in,
        "markOutSec": r_out,
    }

    dispatched = False
    bridge_result = None
    if payload.dispatch_to_resolve:
        bridge_result = await _dispatch_bgm_to_resolve(
            resolve_payload=resolve_payload,
            rendered_bgm_path=str(result["rendered_bgm_path"]),
            bin_name=payload.bin_name,
            timeline_fps=payload.timeline_fps,
            track_index=payload.track_index,
            timeline_start_frame=payload.timeline_start_frame,
            duration_frames=duration_frames,
            duration_sec=duration_sec,
        )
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


@router.get("/engines", response_model=BgmEnginesResponse)
async def list_bgm_engines() -> BgmEnginesResponse:
    """Inspect and return availability of all free local BGM generation backends."""
    raw_engines = get_available_engines()
    engines = [BgmEngineInfo(**item) for item in raw_engines]
    recommended = "procedural_bed"
    for preferred in ("acestep_mlx", "stable_audio_3_small", "stem_library", "procedural_bed"):
        if any(e.id == preferred and e.available for e in engines):
            recommended = preferred
            break
    return BgmEnginesResponse(engines=engines, recommended_default=recommended)


@router.post("/direct", response_model=BgmDirectResponse)
async def direct_bgm_cues(payload: BgmDirectRequest) -> BgmDirectResponse:
    """Parse an imported bgm_cue_sheet.json or auto-direct scenes & silence drops from SRT + script."""
    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]
    effective_duration = payload.timeline_duration_sec
    snap_in, snap_out = None, None

    if (payload.clamp_to_timeline or payload.use_mark_in_out) and bridge_manager.is_connected():
        tl_dur, _, _, snap_in, snap_out = await _resolve_timeline_bounds()
        if payload.clamp_to_timeline and tl_dur is not None:
            effective_duration = tl_dur
    try:
        r_in, r_out = resolve_effective_range(
            payload.use_mark_in_out, payload.mark_in_sec, payload.mark_out_sec, snap_in, snap_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        if payload.cue_sheet_json and payload.cue_sheet_json.strip():
            raw_sheet = parse_and_validate_cue_sheet(
                payload.cue_sheet_json,
                timeline_duration_sec=effective_duration,
            )
            source = "imported_json"
        else:
            if not payload.srt_text.strip() and not payload.script_text.strip():
                raise HTTPException(
                    status_code=400,
                    detail="Provide srt_text, script_text, or cue_sheet_json to direct BGM scenes.",
                )
            raw_sheet = generate_cue_sheet_from_srt(
                srt_text=payload.srt_text,
                script_text=payload.script_text,
                timeline_duration_sec=effective_duration,
                video_title=payload.video_title,
                preset=payload.preset,
                use_local_llm=payload.use_local_llm,
            )
            source = "local_llm" if payload.use_local_llm else "srt_director"
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    cue_sheet = BgmCueSheet(**raw_sheet)
    if r_in is not None and r_out is not None:
        filtered_scenes = []
        for sc in cue_sheet.scenes:
            s = max(sc.start_sec, r_in)
            e = min(sc.end_sec, r_out)
            if e > s:
                filtered_scenes.append(sc.model_copy(update={"start_sec": round(s, 3), "end_sec": round(e, 3)}))
        filtered_drops = [
            d for d in cue_sheet.silence_drops if d.end_sec > r_in and d.start_sec < r_out
        ]
        cue_sheet = cue_sheet.model_copy(update={"scenes": filtered_scenes, "silence_drops": filtered_drops})
    return BgmDirectResponse(
        job_id=resolved_job_id,
        cue_sheet=cue_sheet,
        source=source,
    )


@router.post("/generate-scene", response_model=BgmGenerateSceneResponse)
async def generate_single_bgm_scene(payload: BgmGenerateSceneRequest) -> BgmGenerateSceneResponse:
    """Generate or re-roll a single scene WAV locally with seed caching."""
    bgm_dir = get_project_media_dir("bgm", payload.job_id) / "scenes"
    try:
        gen = generate_scene_audio(
            scene=payload.scene.model_dump(),
            out_dir=bgm_dir,
            backend=payload.backend,
            pad_tail_sec=1.5,
            allow_fallback=payload.allow_fallback,
        )
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    audio_path = Path(str(gen["audio_path"])).resolve()
    _SCENE_AUDIO_INDEX[(payload.job_id, payload.scene.id)] = audio_path

    return BgmGenerateSceneResponse(
        job_id=payload.job_id,
        scene_id=payload.scene.id,
        backend_used=str(gen["backend"]),
        requested_backend=str(gen["requested_backend"]),
        fallback_used=bool(gen.get("fallback_used", False)),
        audio_path=str(audio_path),
        audio_url=f"/api/bgm/scene-audio/{payload.job_id}/{payload.scene.id}",
        duration_sec=float(gen["duration_sec"]),
        cached=bool(gen.get("cached", False)),
    )


@router.get("/scene-audio/{job_id}/{scene_id}")
async def stream_scene_audio(job_id: str, scene_id: str) -> FileResponse:
    """Stream an individual generated scene WAV for quick auditioning in Tab 4."""
    cached = _SCENE_AUDIO_INDEX.get((job_id, scene_id))
    if cached and cached.is_file():
        return FileResponse(cached, media_type="audio/wav")

    scenes_dir = get_project_media_dir("bgm", job_id) / "scenes"
    if scenes_dir.is_dir():
        matches = sorted(scenes_dir.glob(f"{scene_id}_*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
        if matches:
            return FileResponse(matches[0], media_type="audio/wav")
    raise HTTPException(status_code=404, detail=f"Scene audio not generated yet: {scene_id}")


@router.post("/render-multicue", response_model=BgmMultiCueRenderResponse)
async def render_multicue_bgm_job(payload: BgmMultiCueRenderRequest) -> BgmMultiCueRenderResponse:
    """Generate any missing scene cues, stitch with beat crossfades & silence drops, duck, and export to Track A4."""
    effective_duration = payload.cue_sheet.timeline_duration_sec
    speech_intervals = list(payload.speech_intervals)
    sfx_timestamps = list(payload.sfx_timestamps_sec)
    snap_in, snap_out = None, None

    if (payload.clamp_to_timeline or payload.use_mark_in_out) and bridge_manager.is_connected():
        tl_dur, tl_speech, tl_cuts, snap_in, snap_out = await _resolve_timeline_bounds()
        if payload.clamp_to_timeline and tl_dur is not None:
            effective_duration = tl_dur
        if not speech_intervals and tl_speech:
            from app.core.sfx_schemas import TimeInterval

            speech_intervals = [TimeInterval(**iv) for iv in tl_speech]
        if not sfx_timestamps and tl_cuts:
            sfx_timestamps = tl_cuts

    try:
        r_in, r_out = resolve_effective_range(
            payload.use_mark_in_out, payload.mark_in_sec, payload.mark_out_sec, snap_in, snap_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    offset_sec = 0.0
    target_scenes = list(payload.cue_sheet.scenes)
    target_drops = list(payload.cue_sheet.silence_drops)
    if r_in is not None and r_out is not None:
        effective_duration = round(r_out - r_in, 4)
        offset_sec = r_in
        speech_intervals = _shift_intervals_to_range(speech_intervals, r_in, r_out)
        sfx_timestamps = [round(t - r_in, 3) for t in sfx_timestamps if r_in <= t <= r_out]
        shifted_scenes = []
        for sc in target_scenes:
            s = max(sc.start_sec, r_in)
            e = min(sc.end_sec, r_out)
            if e > s:
                shifted_scenes.append(sc.model_copy(update={"start_sec": round(s - r_in, 3), "end_sec": round(e - r_in, 3)}))
        target_scenes = shifted_scenes
        shifted_drops = []
        for dr in target_drops:
            s = max(dr.start_sec, r_in)
            e = min(dr.end_sec, r_out)
            if e > s:
                shifted_drops.append(dr.model_copy(update={"start_sec": round(s - r_in, 3), "end_sec": round(e - r_in, 3)}))
        target_drops = shifted_drops

    bgm_dir = get_project_media_dir("bgm", payload.job_id)
    scenes_dir = bgm_dir / "scenes"
    backend_used = payload.backend

    ready_scenes = []
    for scene in target_scenes:
        if scene.audio_path and Path(scene.audio_path).is_file():
            ready_scenes.append(scene)
            continue
        try:
            gen = generate_scene_audio(
                scene=scene.model_dump(),
                out_dir=scenes_dir,
                backend=payload.backend,
                pad_tail_sec=1.5,
                allow_fallback=payload.allow_fallback,
            )
        except (ValueError, RuntimeError, FileNotFoundError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        backend_used = str(gen["backend"])
        audio_path = str(Path(str(gen["audio_path"])).resolve())
        _SCENE_AUDIO_INDEX[(payload.job_id, scene.id)] = Path(audio_path)
        ready_scenes.append(scene.model_copy(update={"audio_path": audio_path}))

    try:
        result = render_multicue_bgm(
            scenes=ready_scenes,
            silence_drops=target_drops,
            out_dir=bgm_dir,
            timeline_duration_sec=effective_duration,
            speech_intervals=speech_intervals,
            sfx_timestamps_sec=sfx_timestamps,
            settings=payload.settings,
            timeline_fps=payload.timeline_fps,
            dialogue_wav_path=payload.dialogue_wav_path,
            dialogue_lufs=payload.dialogue_lufs,
            build_preview_mix=payload.build_preview_mix,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    markers = result["markers"]
    duration_sec = float(result["duration_sec"])
    duration_frames = max(1, int(round(duration_sec * payload.timeline_fps)))
    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "trackIndex": payload.track_index,
        "replaceExisting": payload.replace_existing,
        "addMarkers": payload.add_markers,
        "filePath": str(result["rendered_bgm_path"]),
        "offsetSec": offset_sec,
        "durationFrames": duration_frames,
        "durationMs": int(round(duration_sec * 1000.0)),
        "markers": [m.model_dump() for m in markers] if payload.add_markers else [],
        "useMarkInOut": payload.use_mark_in_out,
        "markInSec": r_in,
        "markOutSec": r_out,
    }

    dispatched = False
    bridge_result = None
    if payload.dispatch_to_resolve:
        bridge_result = await _dispatch_bgm_to_resolve(
            resolve_payload=resolve_payload,
            rendered_bgm_path=str(result["rendered_bgm_path"]),
            bin_name=payload.bin_name,
            timeline_fps=payload.timeline_fps,
            track_index=payload.track_index,
            timeline_start_frame=payload.timeline_start_frame,
            duration_frames=duration_frames,
            duration_sec=duration_sec,
        )
        dispatched = True

    return BgmMultiCueRenderResponse(
        job_id=payload.job_id,
        backend_used=backend_used,
        dialogue_lufs=float(result["dialogue_lufs"]),
        bgm_lufs=float(result["bgm_lufs"]),
        rendered_bgm_path=str(result["rendered_bgm_path"]),
        preview_mix_path=result["preview_mix_path"] if isinstance(result["preview_mix_path"], str) else None,
        duration_sec=duration_sec,
        scenes_rendered=int(result["scenes_rendered"]),
        silence_drops_applied=int(result["silence_drops_applied"]),
        markers=markers,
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

    target = find_job_media_file("bgm", job_id, filename)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail=f"BGM audio not rendered yet: {kind}")
    return FileResponse(target, media_type="audio/wav")
