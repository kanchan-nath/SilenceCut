"""FastAPI routes for Phase 5 Auto-SFX catalog, visual cues, planning, and rendering."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.bridge.manager import bridge_manager
from app.core.media_storage import get_project_media_dir
from app.core.range_scope import filter_cuts_to_range, filter_items_by_range, resolve_effective_range
from app.core.sfx_library import (
    DEFAULT_DIALOGUE_LUFS,
    SFX_CACHE_DIR,
    SFX_LIBRARY_DIR,
    index_sfx_library,
    load_sfx_catalog,
    measure_integrated_lufs,
    render_leveled_sfx_clip,
    summarize_catalog_counts,
)
from app.core.sfx_planner import plan_sfx_cues
from app.core.sfx_schemas import (
    ResolveSfxClipPayload,
    SfxCatalogResponse,
    SfxCue,
    SfxPlanRequest,
    SfxPlanResponse,
    SfxRenderRequest,
    SfxRenderResponse,
    VisualCuesRequest,
    VisualCuesResponse,
)
from app.core.visual_cues import (
    detect_visual_scene_cuts,
    remap_visual_cues_to_timeline,
    summarize_visual_cues_by_kind,
)

router = APIRouter(prefix="/api/sfx", tags=["sfx"])


@router.get("/catalog", response_model=SfxCatalogResponse)
async def get_sfx_catalog() -> SfxCatalogResponse:
    """Return the indexed local SFX library catalog (auto-indexing if needed)."""
    assets = load_sfx_catalog(auto_index=True)
    return SfxCatalogResponse(
        library_dir=str(SFX_LIBRARY_DIR.resolve()),
        cache_dir=str(SFX_CACHE_DIR.resolve()),
        total_assets=len(assets),
        by_category=summarize_catalog_counts(assets),
        assets=assets,
    )


@router.post("/reindex", response_model=SfxCatalogResponse)
async def reindex_sfx_catalog(force: bool = False) -> SfxCatalogResponse:
    """Rescan sfx_library/, strip leading/trailing dead air, and recompute peak offsets."""
    assets = index_sfx_library(force=force)
    return SfxCatalogResponse(
        library_dir=str(SFX_LIBRARY_DIR.resolve()),
        cache_dir=str(SFX_CACHE_DIR.resolve()),
        total_assets=len(assets),
        by_category=summarize_catalog_counts(assets),
        assets=assets,
    )


@router.get("/audio/{asset_id}")
async def stream_sfx_audio(asset_id: str) -> FileResponse:
    """Stream a trimmed cached SFX WAV file for instant browser auditioning."""
    assets = load_sfx_catalog(auto_index=False)
    for asset in assets:
        if asset.id == asset_id and Path(asset.cached_wav_path).is_file():
            return FileResponse(asset.cached_wav_path, media_type="audio/wav")
    raise HTTPException(status_code=404, detail=f"SFX asset not found: {asset_id}")


@router.post("/visual-cues", response_model=VisualCuesResponse)
async def analyze_visual_cues(payload: VisualCuesRequest) -> VisualCuesResponse:
    """Detect & classify visual scene events via FFmpeg + NumPy, remapping to post-SilenceCut clock."""
    try:
        cues = detect_visual_scene_cuts(
            video_path=payload.file_path,
            scene_threshold=payload.scene_threshold,
            min_gap_sec=payload.min_gap_sec,
            sample_fps=payload.sample_fps,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    remapped = False
    if payload.kept_segments:
        cues = remap_visual_cues_to_timeline(
            cues=cues,
            kept_segments=payload.kept_segments,
            min_gap_sec=payload.min_gap_sec,
        )
        remapped = True

    return VisualCuesResponse(
        file_path=payload.file_path,
        total_cues=len(cues),
        remapped_to_timeline=remapped,
        by_kind=summarize_visual_cues_by_kind(cues),
        cues=cues,
    )


@router.post("/plan", response_model=SfxPlanResponse)
async def create_sfx_plan(payload: SfxPlanRequest) -> SfxPlanResponse:
    """Generate a cooldown-filtered, peak-synced, A2/A3-assigned SFX plan."""
    r_in, r_out = None, None
    if payload.use_mark_in_out:
        try:
            r_in, r_out = resolve_effective_range(True, payload.mark_in_sec, payload.mark_out_sec)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    catalog = load_sfx_catalog(auto_index=True)
    cues, provider_used = plan_sfx_cues(request=payload, catalog=catalog)
    if r_in is not None and r_out is not None:
        cues = filter_cuts_to_range(cues, r_in, r_out, time_key="timestamp_sec")
    return SfxPlanResponse(
        provider_used=provider_used,
        dialogue_lufs=payload.dialogue_lufs,
        catalog_count=len(catalog),
        total_cues=len(cues),
        cues=cues,
    )


@router.post("/render", response_model=SfxRenderResponse)
async def render_sfx_job(payload: SfxRenderRequest) -> SfxRenderResponse:
    """Render voice-relative pre-leveled SFX WAVs and build the Resolve apply_sfx payload."""
    r_in, r_out = None, None
    if payload.use_mark_in_out:
        try:
            r_in, r_out = resolve_effective_range(True, payload.mark_in_sec, payload.mark_out_sec)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    dialogue_lufs = payload.dialogue_lufs
    if dialogue_lufs is None:
        if payload.dialogue_wav_path and Path(payload.dialogue_wav_path).is_file():
            dialogue_lufs = measure_integrated_lufs(
                payload.dialogue_wav_path,
                fallback_lufs=DEFAULT_DIALOGUE_LUFS,
            )
        else:
            dialogue_lufs = DEFAULT_DIALOGUE_LUFS

    out_dir = get_project_media_dir("sfx", payload.job_id)

    rendered_cues: list[SfxCue] = []
    resolve_clips: list[dict] = []
    target_cues = (
        filter_cuts_to_range(payload.cues, r_in, r_out, time_key="timestamp_sec")
        if (r_in is not None and r_out is not None)
        else payload.cues
    )

    for cue in target_cues:
        out_wav = out_dir / f"{cue.id}_{cue.category}.wav"
        effective_gain = round(cue.target_gain_db + payload.global_gain_offset_db, 2)
        try:
            rendered_path = render_leveled_sfx_clip(
                source_wav_path=cue.cached_wav_path,
                out_wav_path=out_wav,
                category=cue.category,
                gain_db=effective_gain,
                duration_ms=cue.duration_ms,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        updated = cue.model_copy(
            update={
                "target_gain_db": effective_gain,
                "rendered_wav_path": str(rendered_path.resolve()),
            }
        )
        rendered_cues.append(updated)

        aligned_sec = max(0.0, cue.timestamp_sec - (cue.peak_offset_ms / 1000.0))
        duration_frames = max(1, int(round((cue.duration_ms / 1000.0) * payload.timeline_fps)))
        resolve_clips.append(
            ResolveSfxClipPayload(
                filePath=str(rendered_path.resolve()),
                trackIndex=cue.track_index,
                recordFrame=cue.record_frame,
                offsetSec=round(aligned_sec, 4),
                durationFrames=duration_frames,
                durationMs=cue.duration_ms,
                category=cue.category,
                label=cue.asset_name,
            ).model_dump()
        )

    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "clips": resolve_clips,
    }

    dispatched = False
    bridge_result = None
    if payload.dispatch_to_resolve:
        if not bridge_manager.is_connected():
            raise HTTPException(
                status_code=503,
                detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
            )
        bridge_result = await bridge_manager.execute_command("apply_sfx", resolve_payload)
        dispatched = True

    return SfxRenderResponse(
        job_id=payload.job_id,
        dialogue_lufs=dialogue_lufs,
        output_dir=str(out_dir.resolve()),
        rendered_count=len(rendered_cues),
        cues=rendered_cues,
        resolve_payload=resolve_payload,
        dispatched=dispatched,
        bridge_result=bridge_result,
    )


@router.post("/resolve-context")
async def get_resolve_sfx_context(
    track_index: int = Query(default=1, ge=1, le=12),
    use_mark_in_out: bool = Query(default=False),
    mark_in_sec: float | None = Query(default=None),
    mark_out_sec: float | None = Query(default=None),
) -> dict:
    """Pull active Resolve timeline clips, cut boundaries, and media paths for Auto-SFX."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Run Workspace > Scripts > SilenceCut inside Resolve.",
        )

    snapshot = await bridge_manager.execute_command("get_timeline_snapshot", {"track_index": track_index})
    items = snapshot.get("items") or []
    snap_has_mark = bool(snapshot.get("has_mark_in_out"))
    snap_mark_in = snapshot.get("mark_in_sec") if snap_has_mark else None
    snap_mark_out = snapshot.get("mark_out_sec") if snap_has_mark else None
    try:
        r_in, r_out = resolve_effective_range(
            use_mark_in_out, mark_in_sec, mark_out_sec, snap_mark_in, snap_mark_out
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if r_in is not None and r_out is not None:
        items = filter_items_by_range(items, r_in, r_out, start_key="tl_start", end_key="tl_end")

    cut_boundaries: list[float] = []
    speech_intervals: list[dict[str, float]] = []
    file_paths: list[str] = []

    for idx, item in enumerate(items):
        tl_start = float(item.get("tl_start") or 0.0)
        tl_end = float(item.get("tl_end") or 0.0)
        if tl_end > tl_start:
            speech_intervals.append({"start_sec": round(tl_start, 3), "end_sec": round(tl_end, 3)})
        if idx < len(items) - 1 and tl_end > 0.2:
            cut_boundaries.append(round(tl_end, 3))
        fp = str(item.get("file_path") or "").strip()
        if fp and fp not in file_paths:
            file_paths.append(fp)

    timeline_fps = float(snapshot.get("timeline_fps") or 24.0)
    raw_start_frame = snapshot.get("timeline_start_frame")
    timeline_start_frame = (
        int(raw_start_frame)
        if raw_start_frame is not None
        else int(round(3600.0 * timeline_fps))
    )
    return {
        "timeline_name": snapshot.get("timeline_name", ""),
        "timeline_fps": timeline_fps,
        "timeline_start_frame": timeline_start_frame,
        "clip_count": len(items),
        "cut_boundaries_sec": cut_boundaries,
        "speech_intervals": speech_intervals,
        "file_paths": file_paths,
        "has_mark_in_out": snap_has_mark,
        "mark_in_sec": float(snap_mark_in) if snap_mark_in is not None else None,
        "mark_out_sec": float(snap_mark_out) if snap_mark_out is not None else None,
    }
