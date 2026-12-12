"""FastAPI routes for Tab 10: Facecam Pro Enhancer (3D LUT Color Suite + Low-Light Polish)."""

from __future__ import annotations

import asyncio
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
from app.core.facecam_analyzer import (
    FACECAM_PRESETS,
    analyze_rgb_frames,
    compute_adaptive_cdl,
    resolve_effective_mode,
    sample_video_frames_rgb,
)
from app.core.facecam_engine import (
    build_ffmpeg_facecam_filter_chain,
    render_before_after_preview,
    render_mode_b_videotoolbox_clip,
    resolve_drx_path,
)
from app.core.facecam_lut import (
    compute_adaptive_color_grade,
    write_cube_lut,
)
from app.core.facecam_schemas import (
    FacecamAnalyzeRequest,
    FacecamAnalyzeResponse,
    FacecamApplyRequest,
    FacecamApplyResponse,
    FacecamClipInfo,
    FacecamContextResponse,
    FacecamPresetInfo,
)

router = APIRouter(prefix="/api/facecam", tags=["facecam"])


def _probe_video_duration(video_path: Path) -> float:
    import shutil
    import subprocess

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 10.0
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    try:
        return max(0.2, float((proc.stdout or "").strip()))
    except ValueError:
        return 10.0


@router.get("/presets", response_model=list[FacecamPresetInfo])
async def list_facecam_presets() -> list[FacecamPresetInfo]:
    """Return all 4 built-in DSLR-style facecam presets."""
    return FACECAM_PRESETS


@router.get("/context", response_model=FacecamContextResponse)
async def get_facecam_context(
    track_index: int = Query(default=1, ge=1, le=16),
) -> FacecamContextResponse:
    """Inspect active Resolve timeline video tracks, clips, and marked In/Out range."""
    if not bridge_manager.is_connected():
        return FacecamContextResponse(connected=False, track_index=track_index)

    try:
        snap = await bridge_manager.execute_command(
            "get_facecam_context",
            {"track_index": track_index},
        )
    except BridgeUnavailableError:
        return FacecamContextResponse(connected=False, track_index=track_index)
    except BridgeExecutionError as exc:
        if "Unsupported bridge action: get_facecam_context" in str(exc):
            try:
                snap = await bridge_manager.execute_command(
                    "get_timeline_snapshot",
                    {"track_index": track_index},
                )
            except (BridgeUnavailableError, BridgeExecutionError) as fb_exc:
                raise HTTPException(status_code=502, detail=str(fb_exc)) from fb_exc
        else:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    tl_fps = float(snap.get("timeline_fps") or 24.0)
    raw_items = snap.get("items") or []
    clips: list[FacecamClipInfo] = []
    for idx, it in enumerate(raw_items):
        tl_start = max(0.0, float(it.get("tl_start") or 0.0))
        tl_end = max(tl_start, float(it.get("tl_end") or tl_start))
        clips.append(
            FacecamClipInfo(
                clip_index=int(it.get("clip_index", idx)),
                name=str(it.get("name") or f"Clip {idx + 1}"),
                file_path=str(it.get("file_path") or ""),
                tl_start=round(tl_start, 3),
                tl_end=round(tl_end, 3),
                duration_sec=round(max(0.0, tl_end - tl_start), 3),
                src_start_frame=float(it.get("src_start_frame") or 0.0),
                src_end_frame=float(it.get("src_end_frame") or 0.0),
                clip_fps=float(it.get("clip_fps") or tl_fps),
                in_marked_range=bool(it.get("in_marked_range", True)),
            )
        )

    return FacecamContextResponse(
        connected=True,
        timeline_name=str(snap.get("timeline_name") or ""),
        timeline_fps=tl_fps,
        timeline_start_frame=int(snap.get("timeline_start_frame") or 0),
        track_index=int(snap.get("track_index") or track_index),
        video_track_count=max(1, int(snap.get("video_track_count") or 1)),
        has_mark_in_out=bool(snap.get("has_mark_in_out", False)),
        mark_in_sec=(
            round(float(snap["mark_in_sec"]), 3)
            if snap.get("mark_in_sec") is not None
            else None
        ),
        mark_out_sec=(
            round(float(snap["mark_out_sec"]), 3)
            if snap.get("mark_out_sec") is not None
            else None
        ),
        clips=clips,
    )


async def _resolve_source_and_range(
    source_mode: str,
    file_path: str | None,
    track_index: int,
    use_mark_in_out: bool,
    range_start_sec: float | None,
    range_end_sec: float | None,
) -> tuple[Path, float, float, float, float, list[int], FacecamContextResponse | None]:
    """Return (source_file, src_sample_start, src_sample_end, tl_start, tl_end, target_clip_indices, ctx)."""
    if source_mode == "file":
        if not file_path or not file_path.strip():
            raise HTTPException(status_code=400, detail="file_path is required when source_mode='file'.")
        p = Path(file_path.strip())
        if not p.is_file():
            raise HTTPException(status_code=404, detail=f"Video file not found: {p}")
        total_dur = _probe_video_duration(p)
        s = max(0.0, float(range_start_sec or 0.0))
        e = min(total_dur, float(range_end_sec)) if range_end_sec and range_end_sec > s else total_dur
        return p, s, e, s, e, [], None

    ctx = await get_facecam_context(track_index=track_index)
    if not ctx.connected:
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )
    if not ctx.clips:
        raise HTTPException(status_code=404, detail=f"No video clips found on Track V{track_index}.")

    # Determine sample range from explicit override, Resolve Mark In/Out, or full track
    if range_start_sec is not None and range_end_sec is not None and range_end_sec > range_start_sec:
        tl_in, tl_out = float(range_start_sec), float(range_end_sec)
    elif use_mark_in_out and ctx.has_mark_in_out and ctx.mark_in_sec is not None and ctx.mark_out_sec is not None and ctx.mark_out_sec > ctx.mark_in_sec:
        tl_in, tl_out = ctx.mark_in_sec, ctx.mark_out_sec
    else:
        tl_in = min(c.tl_start for c in ctx.clips)
        tl_out = max(c.tl_end for c in ctx.clips)

    overlapping = [
        c for c in ctx.clips if c.tl_end > tl_in + 0.01 and c.tl_start < tl_out - 0.01
    ]
    if not overlapping:
        overlapping = [ctx.clips[0]]

    primary = next((c for c in overlapping if c.file_path and Path(c.file_path).is_file()), None)
    if not primary:
        raise HTTPException(
            status_code=404,
            detail="None of the overlapping facecam clips have an accessible local file path on disk.",
        )

    clip_fps = primary.clip_fps if primary.clip_fps > 0 else ctx.timeline_fps
    src_base = max(0.0, primary.src_start_frame / clip_fps)
    overlap_start = max(primary.tl_start, tl_in)
    overlap_end = min(primary.tl_end, tl_out)
    src_in = src_base + max(0.0, overlap_start - primary.tl_start)
    src_out = src_base + max(0.2, overlap_end - primary.tl_start)

    return (
        Path(primary.file_path),
        src_in,
        src_out,
        tl_in,
        tl_out,
        [c.clip_index for c in overlapping],
        ctx,
    )


def _build_per_clip_lut_map(
    clips: list[FacecamClipInfo],
    target_indices: list[int],
    timeline_fps: float,
    payload: FacecamApplyRequest,
    work_dir: Path,
    default_lut_path: Path,
) -> dict[str, str]:
    """Sample 3 lightweight keyframes per clip (capped for M2 speed) and compile per-clip .cube LUTs."""
    selected = (
        [c for c in clips if c.clip_index in set(target_indices)]
        if target_indices
        else list(clips)
    )
    decodable = [c for c in selected if c.file_path and Path(c.file_path).is_file() and c.duration_sec > 0.1]
    if not decodable:
        return {}

    # Cap direct per-clip sampling to 12 clips so long timelines stay fast & cool on M2
    max_sampled = 12
    if len(decodable) <= max_sampled:
        sampled_clips = decodable
    else:
        step = (len(decodable) - 1) / float(max_sampled - 1)
        sampled_clips = [decodable[int(round(i * step))] for i in range(max_sampled)]

    sampled_luts: list[tuple[float, str]] = []
    lut_map: dict[str, str] = {}
    tag = uuid.uuid4().hex[:5]

    for clip in sampled_clips:
        c_fps = clip.clip_fps if clip.clip_fps > 0 else timeline_fps
        c_src_in = max(0.0, clip.src_start_frame / c_fps)
        c_src_out = c_src_in + max(0.2, clip.duration_sec)
        try:
            c_frames = sample_video_frames_rgb(
                Path(clip.file_path), c_src_in, c_src_out, num_samples=3, target_width=240
            )
            c_tel = analyze_rgb_frames(c_frames)
            c_grade = compute_adaptive_color_grade(c_tel, payload.overrides)
            c_lut_path = work_dir / f"SilenceCut_Facecam_c{clip.clip_index}_{tag}.cube"
            write_cube_lut(
                c_grade,
                c_lut_path,
                lut_size=payload.overrides.lut_size,
                title=f"SilenceCut Facecam Clip {clip.clip_index}",
            )
            lut_map[str(clip.clip_index)] = str(c_lut_path)
            sampled_luts.append((clip.tl_start, str(c_lut_path)))
        except Exception:
            lut_map[str(clip.clip_index)] = str(default_lut_path)

    # For any remaining clips on very long timelines, assign nearest sampled checkpoint LUT
    if sampled_luts and len(decodable) > max_sampled:
        for clip in decodable:
            key = str(clip.clip_index)
            if key not in lut_map:
                nearest = min(sampled_luts, key=lambda pair: abs(pair[0] - clip.tl_start))
                lut_map[key] = nearest[1]

    return lut_map


@router.post("/analyze", response_model=FacecamAnalyzeResponse)
async def analyze_facecam(payload: FacecamAnalyzeRequest) -> FacecamAnalyzeResponse:
    """Sample 5 frames across facecam range, compute adaptive Pro 3D LUT & pixel-accurate preview."""
    src_path, src_in, src_out, tl_in, tl_out, clip_indices, ctx = await _resolve_source_and_range(
        source_mode=payload.source_mode,
        file_path=payload.file_path,
        track_index=payload.track_index,
        use_mark_in_out=payload.use_mark_in_out,
        range_start_sec=payload.range_start_sec,
        range_end_sec=payload.range_end_sec,
    )

    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]
    work_dir = get_project_media_dir("facecam", resolved_job_id)

    def _run_analyze() -> tuple:
        frames = sample_video_frames_rgb(src_path, src_in, src_out, num_samples=5, target_width=320)
        telemetry_ = analyze_rgb_frames(frames)
        cdl_ = compute_adaptive_cdl(telemetry_, payload.overrides)
        pro_grade_ = compute_adaptive_color_grade(telemetry_, payload.overrides)
        eff_mode_ = resolve_effective_mode(payload.overrides.mode, telemetry_)
        include_denoise_ = eff_mode_ == "ffmpeg_lowlight"

        tag_ = uuid.uuid4().hex[:6]
        lut_path_: Path | None = None
        if payload.overrides.use_3d_lut:
            lut_path_ = work_dir / f"SilenceCut_Facecam_preview_{tag_}.cube"
            write_cube_lut(
                pro_grade_,
                lut_path_,
                lut_size=payload.overrides.lut_size,
                title=f"SilenceCut Facecam {payload.overrides.preset_id}",
            )

        filter_chain_ = build_ffmpeg_facecam_filter_chain(
            telemetry_, cdl_, payload.overrides, include_denoise=include_denoise_, lut_path=lut_path_
        )

        raw_name_ = f"raw_{tag_}.jpg"
        enh_name_ = f"enh_{tag_}.jpg"
        mid_sec_ = src_in + max(0.0, (src_out - src_in) * 0.5)
        render_before_after_preview(
            src_path,
            sample_sec=mid_sec_,
            raw_out=work_dir / raw_name_,
            enhanced_out=work_dir / enh_name_,
            filter_chain=filter_chain_,
        )
        return telemetry_, cdl_, pro_grade_, eff_mode_, lut_path_, filter_chain_, raw_name_, enh_name_

    try:
        (
            telemetry,
            cdl,
            pro_grade,
            eff_mode,
            lut_path,
            filter_chain,
            raw_name,
            enh_name,
        ) = await asyncio.to_thread(_run_analyze)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return FacecamAnalyzeResponse(
        job_id=resolved_job_id,
        source_file_path=str(src_path),
        range_start_sec=round(tl_in, 3),
        range_end_sec=round(tl_out, 3),
        duration_sec=round(max(0.0, tl_out - tl_in), 3),
        target_clip_indices=clip_indices,
        total_track_clips=len(ctx.clips) if ctx else 1,
        telemetry=telemetry,
        effective_mode=eff_mode,
        cdl=cdl,
        pro_grade=pro_grade,
        lut_path=str(lut_path) if lut_path else None,
        raw_preview_url=f"/api/facecam/preview/{resolved_job_id}/{raw_name}",
        enhanced_preview_url=f"/api/facecam/preview/{resolved_job_id}/{enh_name}",
        filter_chain_summary=filter_chain,
    )


@router.post("/apply", response_model=FacecamApplyResponse)
async def apply_facecam_enhancement(payload: FacecamApplyRequest) -> FacecamApplyResponse:
    """Compile 33x33x33 .cube 3D LUT(s) and apply to DaVinci Resolve Color Page or Mode B VideoToolbox."""
    src_path, src_in, src_out, tl_in, tl_out, auto_clip_indices, ctx = await _resolve_source_and_range(
        source_mode=payload.source_mode,
        file_path=payload.file_path,
        track_index=payload.source_track_index,
        use_mark_in_out=payload.use_mark_in_out,
        range_start_sec=payload.range_start_sec,
        range_end_sec=payload.range_end_sec,
    )

    resolved_job_id = (payload.job_id or "").strip() or uuid.uuid4().hex[:10]
    work_dir = get_project_media_dir("facecam", resolved_job_id)

    # Empty clipIndices list = ALL clips on the facecam track in SilenceCut.lua
    if payload.apply_scope == "entire_track":
        target_clips: list[int] = []
    else:
        target_clips = payload.target_clip_indices or auto_clip_indices

    def _prepare_grade_and_luts() -> tuple:
        frames_ = sample_video_frames_rgb(src_path, src_in, src_out, num_samples=5, target_width=320)
        telemetry_ = analyze_rgb_frames(frames_)
        cdl_ = compute_adaptive_cdl(telemetry_, payload.overrides)
        pro_grade_ = compute_adaptive_color_grade(telemetry_, payload.overrides)
        eff_mode_ = resolve_effective_mode(payload.overrides.mode, telemetry_)

        lut_path_: Path | None = None
        clip_lut_map_: dict[str, str] = {}
        if payload.overrides.use_3d_lut:
            lut_path_ = work_dir / f"SilenceCut_Facecam_{payload.overrides.preset_id}_{uuid.uuid4().hex[:6]}.cube"
            write_cube_lut(
                pro_grade_,
                lut_path_,
                lut_size=payload.overrides.lut_size,
                title=f"SilenceCut Facecam {payload.overrides.preset_id}",
            )
            if payload.overrides.per_clip_auto and ctx and len(ctx.clips) > 1:
                clip_lut_map_ = _build_per_clip_lut_map(
                    clips=ctx.clips,
                    target_indices=target_clips,
                    timeline_fps=ctx.timeline_fps or payload.timeline_fps,
                    payload=payload,
                    work_dir=work_dir,
                    default_lut_path=lut_path_,
                )
        return telemetry_, cdl_, pro_grade_, eff_mode_, lut_path_, clip_lut_map_

    try:
        telemetry, cdl, pro_grade, eff_mode, lut_path, clip_lut_map = await asyncio.to_thread(_prepare_grade_and_luts)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    if eff_mode == "resolve_color_page":
        if not bridge_manager.is_connected():
            raise HTTPException(
                status_code=503,
                detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
            )
        drx_path = resolve_drx_path(payload.overrides.preset_id)
        bridge_payload = {
            "trackIndex": payload.source_track_index,
            "clipIndices": target_clips,
            "useMarkInOut": payload.apply_scope == "marked_range",
            "drxPath": str(drx_path) if drx_path else "",
            "lutPath": str(lut_path) if lut_path else "",
            "clipLutMap": clip_lut_map,
            "lutNodeIndex": 1,
            "cdl": cdl.to_resolve_dict(),
            "backupVersionName": payload.backup_version_name,
            "gradeVersionName": payload.grade_version_name,
        }
        try:
            bridge_res = await bridge_manager.execute_command("apply_facecam_color_grade", bridge_payload)
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        applied = int(bridge_res.get("applied_clips") or 0)
        lut_applied = int(bridge_res.get("lut_applied") or 0)
        scope_label = (
            f"entire Track V{payload.source_track_index}"
            if payload.apply_scope == "entire_track"
            else f"marked range on V{payload.source_track_index}"
        )
        engine_label = (
            f"33x33x33 3D LUT ({len(clip_lut_map)} per-clip LUTs)"
            if clip_lut_map
            else ("33x33x33 3D LUT" if lut_applied > 0 else "ASC-CDL fallback")
        )
        return FacecamApplyResponse(
            job_id=resolved_job_id,
            effective_mode=eff_mode,
            telemetry=telemetry,
            cdl=cdl,
            pro_grade=pro_grade,
            lut_path=str(lut_path) if lut_path else None,
            lut_applied_clips=lut_applied,
            applied_clips=applied,
            drx_path_used=str(drx_path) if drx_path else None,
            bridge_result=bridge_res,
            message=(
                f"Mode A (Color Page {engine_label}): Graded {applied} clip(s) across {scope_label} "
                f"natively on Metal GPU (version '{payload.grade_version_name}')."
            ),
        )

    # Mode B: Hardware VideoToolbox FFmpeg Polish (hqdn3d + 3D LUT + CAS + vignette)
    overlay_clips: list[dict] = []
    last_out_mov: Path | None = None
    total_rendered_sec = 0.0

    if payload.source_mode == "resolve_timeline" and payload.apply_scope == "entire_track" and ctx and ctx.clips:
        for clip in ctx.clips:
            if not clip.file_path or not Path(clip.file_path).is_file():
                continue
            c_dur = max(0.0, clip.tl_end - clip.tl_start)
            if c_dur <= 0.04:
                continue
            c_fps = clip.clip_fps if clip.clip_fps > 0 else ctx.timeline_fps
            c_src_start = max(0.0, clip.src_start_frame / c_fps)
            c_lut = Path(clip_lut_map[str(clip.clip_index)]) if str(clip.clip_index) in clip_lut_map else lut_path
            c_chain = build_ffmpeg_facecam_filter_chain(
                telemetry, cdl, payload.overrides, include_denoise=True, lut_path=c_lut
            )
            out_name = f"SilenceCut_Facecam_c{clip.clip_index}_{payload.overrides.preset_id}_{uuid.uuid4().hex[:5]}.mov"
            out_mov = work_dir / out_name
            try:
                await asyncio.to_thread(
                    render_mode_b_videotoolbox_clip,
                    video_path=Path(clip.file_path),
                    start_sec=c_src_start,
                    duration_sec=c_dur,
                    output_path=out_mov,
                    filter_chain=c_chain,
                )
            except (FileNotFoundError, ValueError, RuntimeError) as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            last_out_mov = out_mov
            total_rendered_sec += c_dur
            overlay_clips.append(
                {
                    "filePath": str(out_mov),
                    "offsetSec": round(clip.tl_start, 4),
                    "durationSec": round(c_dur, 4),
                }
            )
    else:
        filter_chain = build_ffmpeg_facecam_filter_chain(
            telemetry, cdl, payload.overrides, include_denoise=True, lut_path=lut_path
        )
        out_name = f"SilenceCut_Facecam_{payload.overrides.preset_id}_{uuid.uuid4().hex[:6]}.mov"
        out_mov = work_dir / out_name
        dur = max(0.1, src_out - src_in)
        try:
            await asyncio.to_thread(
                render_mode_b_videotoolbox_clip,
                video_path=src_path,
                start_sec=src_in,
                duration_sec=dur,
                output_path=out_mov,
                filter_chain=filter_chain,
            )
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        last_out_mov = out_mov
        total_rendered_sec = dur
        overlay_clips.append(
            {
                "filePath": str(out_mov),
                "offsetSec": round(tl_in, 4),
                "durationSec": round(dur, 4),
            }
        )

    if not overlay_clips:
        raise HTTPException(status_code=404, detail="No decodable facecam clips found on the track.")

    bridge_res = None
    applied = 0
    if payload.source_mode == "resolve_timeline":
        if not bridge_manager.is_connected():
            raise HTTPException(
                status_code=503,
                detail="Rendered Mode B clip(s), but Resolve bridge is disconnected.",
            )
        overlay_payload = {
            "clips": overlay_clips,
            "binName": payload.bin_name,
            "videoTrackIndex": payload.target_video_track,
            "timelineFps": payload.timeline_fps,
            "replaceExisting": payload.replace_existing,
        }
        try:
            bridge_res = await bridge_manager.execute_command("apply_facecam_video_overlay", overlay_payload)
            applied = int(bridge_res.get("placed_clips") or 0)
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return FacecamApplyResponse(
        job_id=resolved_job_id,
        effective_mode=eff_mode,
        telemetry=telemetry,
        cdl=cdl,
        pro_grade=pro_grade,
        lut_path=str(lut_path) if lut_path else None,
        lut_applied_clips=len(overlay_clips) if lut_path else 0,
        applied_clips=applied,
        output_video_path=str(last_out_mov) if last_out_mov else None,
        bridge_result=bridge_res,
        message=(
            f"Mode B (VideoToolbox 3D LUT + Denoise + CAS): Rendered {len(overlay_clips)} clip(s) "
            f"({total_rendered_sec:.1f}s total) and placed on Track V{payload.target_video_track}."
        ),
    )


@router.get("/preview/{job_id}/{filename}")
async def stream_facecam_preview(job_id: str, filename: str) -> FileResponse:
    """Stream Before/After JPEG preview frames for instant split-slider comparison."""
    safe_name = Path(filename).name
    if not safe_name.endswith(".jpg"):
        raise HTTPException(status_code=400, detail="Only .jpg preview frames are served here.")
    target = find_job_media_file("facecam", job_id, safe_name)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail=f"Preview frame not found: {safe_name}")
    return FileResponse(target, media_type="image/jpeg")
