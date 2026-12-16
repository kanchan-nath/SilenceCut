"""FastAPI routes for SilenceCut Motion Graphics & Eclipse Pipeline (Features 13, 14, 15)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.media_storage import find_job_media_file
from app.core.range_scope import fetch_resolve_mark_in_out, filter_items_by_range, resolve_effective_range
from app.core.motion_presets import (
    generate_plan_js,
    get_aspect_dimensions,
    plan_motion_slots,
    words_from_script,
)
from app.core.motion_renderer import DEFAULT_MOTION_FPS, render_motion_plan
from app.core.motion_schemas import (
    MotionPlanRequest,
    MotionPlanResponse,
    MotionRenderApplyRequest,
    MotionRenderApplyResponse,
    MotionSlot,
    MotionWord,
)
from app.core.timeline_asr import transcribe_resolve_audio_track

router = APIRouter(prefix="/api/motion", tags=["motion"])


async def _extract_words_from_resolve(
    *,
    audio_track_index: int,
    model_key: str,
    language: str | None,
    low_power_mode: bool,
) -> tuple[list[MotionWord], float, float, str, list[str]]:
    """Pull active Resolve timeline Audio Track (default A1) and transcribe full timeline locally."""
    asr = await transcribe_resolve_audio_track(
        audio_track_index=audio_track_index,
        model_key=model_key,
        language=language,
        low_power_mode=low_power_mode,
    )
    words = [
        MotionWord(word=w.word, start=w.start, end=w.end)
        for w in asr.words
        if w.word.strip()
    ]
    return words, asr.duration_sec, asr.timeline_fps, asr.timeline_name, asr.warnings


async def _resolve_input_words(
    *,
    source_mode: str,
    words: list[MotionWord],
    script_text: str | None,
    total_duration_sec: float | None,
    audio_track_index: int,
    model_key: str,
    language: str | None,
    low_power_mode: bool,
) -> tuple[list[MotionWord], float | None, float, str, list[str]]:
    """Resolve timed words from explicit words, script text, or active Resolve timeline."""
    if words:
        dur = total_duration_sec or max((w.end for w in words), default=3.0)
        return words, dur, 24.0, "Custom Transcript", []

    if script_text and script_text.strip():
        synthesized = words_from_script(script_text, total_duration_sec=total_duration_sec)
        dur = total_duration_sec or max((w.end for w in synthesized), default=3.0)
        return synthesized, dur, 24.0, "Custom Script", []

    if source_mode == "resolve_timeline":
        return await _extract_words_from_resolve(
            audio_track_index=audio_track_index,
            model_key=model_key,
            language=language,
            low_power_mode=low_power_mode,
        )

    raise HTTPException(
        status_code=400,
        detail="Provide timed words, script_text, or connect DaVinci Resolve with source_mode='resolve_timeline'.",
    )


async def _resolve_motion_range(
    use_mark_in_out: bool,
    mark_in_sec: float | None,
    mark_out_sec: float | None,
) -> tuple[float | None, float | None]:
    if not use_mark_in_out:
        return None, None
    snap_in, snap_out = None, None
    if (mark_in_sec is None or mark_out_sec is None) and bridge_manager.is_connected():
        try:
            mk = await fetch_resolve_mark_in_out(bridge_manager)
            if mk.get("has_mark_in_out"):
                snap_in = mk.get("mark_in_sec")
                snap_out = mk.get("mark_out_sec")
        except (BridgeUnavailableError, BridgeExecutionError):
            pass
    try:
        return resolve_effective_range(True, mark_in_sec, mark_out_sec, snap_in, snap_out)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/plan", response_model=MotionPlanResponse)
async def plan_motion_broll(req: MotionPlanRequest) -> MotionPlanResponse:
    """Analyze transcript/script or active Resolve timeline and build slots + plan.js."""
    r_in, r_out = await _resolve_motion_range(req.use_mark_in_out, req.mark_in_sec, req.mark_out_sec)

    words, total_dur, timeline_fps, timeline_name, warnings = await _resolve_input_words(
        source_mode=req.source_mode,
        words=req.words,
        script_text=req.script_text,
        total_duration_sec=req.total_duration_sec,
        audio_track_index=req.audio_track_index,
        model_key=req.model_key,
        language=req.language,
        low_power_mode=req.low_power_mode,
    )

    if r_in is not None and r_out is not None:
        words = filter_items_by_range(words, r_in, r_out, start_key="start", end_key="end")
        total_dur = r_out

    slots = plan_motion_slots(
        words,
        style=req.style,
        theme=req.theme,
        density=req.density,
        total_duration_sec=total_dur,
    )
    if r_in is not None and r_out is not None:
        slots = filter_items_by_range(slots, r_in, r_out, start_key="start_sec", end_key="end_sec")
    plan_js = generate_plan_js(
        slots,
        style=req.style,
        accent_color=req.accent_color,
        aspect_ratio=req.aspect_ratio,
        fps=DEFAULT_MOTION_FPS,
        name=f"SilenceCut {req.style.replace('_', ' ').title()}",
    )
    width, height = get_aspect_dimensions(req.aspect_ratio)
    effective_dur = round(max(total_dur or 0.0, max((s.end_sec for s in slots), default=3.0)), 3)

    return MotionPlanResponse(
        style=req.style,
        theme=req.theme,
        density=req.density,
        aspect_ratio=req.aspect_ratio,
        width=width,
        height=height,
        fps=DEFAULT_MOTION_FPS,
        total_duration_sec=effective_dur,
        timeline_fps=timeline_fps,
        timeline_name=timeline_name,
        slots=slots,
        plan_js=plan_js,
        warnings=warnings,
    )


@router.post("/render-and-apply", response_model=MotionRenderApplyResponse)
async def render_and_apply_motion_broll(req: MotionRenderApplyRequest) -> MotionRenderApplyResponse:
    """Render plan.js to 30fps H.264 .mp4 clips and optionally place them on Resolve Track V2."""
    warnings: list[str] = []
    timeline_fps = req.timeline_fps
    r_in, r_out = await _resolve_motion_range(req.use_mark_in_out, req.mark_in_sec, req.mark_out_sec)
    slots: list[MotionSlot] = list(req.slots)

    if not slots:
        words, total_dur, detected_fps, _tl_name, plan_warnings = await _resolve_input_words(
            source_mode=req.source_mode,
            words=req.words,
            script_text=req.script_text,
            total_duration_sec=req.total_duration_sec,
            audio_track_index=req.audio_track_index,
            model_key=req.model_key,
            language=req.language,
            low_power_mode=req.low_power_mode,
        )
        warnings.extend(plan_warnings)
        if detected_fps > 0:
            timeline_fps = detected_fps
        if r_in is not None and r_out is not None:
            words = filter_items_by_range(words, r_in, r_out, start_key="start", end_key="end")
            total_dur = r_out
        slots = plan_motion_slots(
            words,
            style=req.style,
            theme=req.theme,
            density=req.density,
            total_duration_sec=total_dur,
        )

    if r_in is not None and r_out is not None:
        slots = filter_items_by_range(slots, r_in, r_out, start_key="start_sec", end_key="end_sec")

    plan_js = req.plan_js or generate_plan_js(
        slots,
        style=req.style,
        accent_color=req.accent_color,
        aspect_ratio=req.aspect_ratio,
        fps=DEFAULT_MOTION_FPS,
        name=f"SilenceCut {req.style.replace('_', ' ').title()}",
    )

    try:
        render_res = await asyncio.to_thread(
            render_motion_plan,
            plan_js=plan_js,
            slots=slots,
            style=req.style,
            aspect_ratio=req.aspect_ratio,
            accent_color=req.accent_color,
            fps=DEFAULT_MOTION_FPS,
            render_engine=req.render_engine,
        )
    except (FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    warnings.extend(render_res.warnings)

    dispatched = False
    bridge_result: dict[str, Any] | None = None

    if req.apply_to_resolve:
        if not bridge_manager.is_connected():
            raise HTTPException(
                status_code=503,
                detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
            )

        resolve_payload = {
            "binName": req.bin_name,
            "timelineFps": timeline_fps,
            "videoTrackIndex": req.video_track_index,
            "audioTrackIndex": req.video_track_index,
            "includeAudio": False,
            "addMarkers": req.add_markers,
            "replaceExisting": req.replace_existing,
            "useMarkInOut": req.use_mark_in_out,
            "markInSec": r_in,
            "markOutSec": r_out,
            "clips": [
                {
                    "id": clip.id,
                    "title": clip.title,
                    "filePath": clip.file_path,
                    "offsetSec": round(clip.start_sec, 4),
                    "targetDurationSec": round(clip.duration_sec, 4),
                    "sourceDurationSec": round(clip.duration_sec, 4),
                    "sourceFps": clip.fps,
                    "hasAudio": False,
                    "style": clip.style,
                    "spokenCue": clip.spoken_cue,
                }
                for clip in sorted(render_res.clips, key=lambda c: (c.start_sec, c.index))
            ],
        }
        try:
            bridge_result = await bridge_manager.execute_command("apply_broll", resolve_payload, timeout_sec=120.0)
            dispatched = True
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return MotionRenderApplyResponse(
        job_id=render_res.job_id,
        style=render_res.style,
        renderer_used=render_res.renderer_used,  # type: ignore[arg-type]
        output_dir=str(render_res.output_dir),
        master_mp4_path=str(render_res.master_mp4_path) if render_res.master_mp4_path else None,
        clips=render_res.clips,
        plan_js=plan_js,
        dispatched=dispatched,
        bridge_result=bridge_result,
        warnings=warnings,
    )


@router.get("/preview/{job_id}/{filename}")
async def preview_motion_clip(job_id: str, filename: str) -> FileResponse:
    """Stream a generated motion-graphic .mp4 clip for inline browser preview."""
    clip_path = find_job_media_file("motion_broll", job_id, filename)
    if clip_path is None or not clip_path.is_file():
        raise HTTPException(status_code=404, detail=f"Motion preview clip not found: {Path(filename).name}")
    return FileResponse(clip_path, media_type="video/mp4")
