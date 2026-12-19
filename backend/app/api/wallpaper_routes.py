"""FastAPI routes for Background Wallpaper (V1 Auto-Loop + Smart Track Shift)."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.media_storage import get_project_media_dir
from app.core.wallpaper_engine import (
    ALLOWED_PREVIEW_EXTENSIONS,
    build_preview_url,
    compute_shift_plan,
    filter_media_pool_clips,
    load_wallpaper_settings,
    make_compound_preview_filename,
    match_wallpaper_clip,
    normalize_clip_from_bridge,
    save_wallpaper_settings,
)
from app.core.wallpaper_schemas import (
    WallpaperApplyRequest,
    WallpaperApplyResponse,
    WallpaperClipInfo,
    WallpaperContextResponse,
    WallpaperImportLocalRequest,
    WallpaperImportLocalResponse,
    WallpaperRemoveRequest,
    WallpaperRemoveResponse,
    WallpaperRenderPreviewRequest,
    WallpaperRenderPreviewResponse,
    WallpaperSettings,
    WallpaperSettingsUpdate,
    WallpaperTrackSummary,
)

router = APIRouter(prefix="/api/wallpaper-bg", tags=["wallpaper_bg"])


@router.get("/settings", response_model=WallpaperSettings)
async def get_wallpaper_settings() -> WallpaperSettings:
    """Return permanently saved Background Wallpaper defaults."""
    return load_wallpaper_settings()


@router.put("/settings", response_model=WallpaperSettings)
async def update_wallpaper_settings(payload: WallpaperSettingsUpdate) -> WallpaperSettings:
    """Persist default wallpaper clip name, V1 lock preference, and Smart Shift preference."""
    current = load_wallpaper_settings()
    updated = WallpaperSettings(
        default_clip_name=(
            payload.default_clip_name
            if payload.default_clip_name is not None
            else current.default_clip_name
        ),
        lock_v1=payload.lock_v1 if payload.lock_v1 is not None else current.lock_v1,
        smart_shift=payload.smart_shift if payload.smart_shift is not None else current.smart_shift,
        recent_clip_names=(
            payload.recent_clip_names
            if payload.recent_clip_names is not None
            else current.recent_clip_names
        ),
    )
    return save_wallpaper_settings(updated)


@router.get("/context", response_model=WallpaperContextResponse)
async def get_wallpaper_context(
    search: str = Query(default="", description="Optional filter for Media Pool clips"),
    clip_name: str = Query(default="", description="Override clip name to match & compute shift plan"),
) -> WallpaperContextResponse:
    """Inspect Resolve Media Pool clips, current timeline video tracks, auto-match, and shift plan."""
    settings = load_wallpaper_settings()
    if not bridge_manager.is_connected():
        return WallpaperContextResponse(connected=False, settings=settings)

    try:
        snap = await bridge_manager.execute_command("get_wallpaper_context", {})
    except BridgeUnavailableError:
        return WallpaperContextResponse(connected=False, settings=settings)
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    project_name = str(snap.get("project_name") or "")
    preview_dir = get_project_media_dir("wallpaper_preview", project_name=project_name, create=False)

    all_clips: list[WallpaperClipInfo] = [
        normalize_clip_from_bridge(raw, cached_preview_dir=preview_dir if preview_dir.is_dir() else None)
        for raw in (snap.get("clips") or [])
        if isinstance(raw, dict)
    ]

    tracks: list[WallpaperTrackSummary] = []
    for raw_t in snap.get("tracks") or []:
        if not isinstance(raw_t, dict):
            continue
        t_idx = int(raw_t.get("track_index") or 1)
        if t_idx < 1:
            continue
        tracks.append(
            WallpaperTrackSummary(
                track_index=t_idx,
                clip_count=max(0, int(raw_t.get("clip_count") or 0)),
                clip_names=[str(n) for n in (raw_t.get("clip_names") or []) if n],
                is_locked=bool(raw_t.get("is_locked", False)),
            )
        )

    target_name = clip_name.strip() or settings.default_clip_name.strip()
    matched = match_wallpaper_clip(all_clips, target_name) if target_name else None
    effective_name = matched.name if matched else target_name

    shift_plan = compute_shift_plan(
        tracks,
        target_clip_name=effective_name,
        smart_shift=settings.smart_shift,
    )

    visible_clips = filter_media_pool_clips(all_clips, search) if search.strip() else all_clips

    return WallpaperContextResponse(
        connected=True,
        project_name=project_name,
        timeline_name=str(snap.get("timeline_name") or ""),
        timeline_fps=float(snap.get("timeline_fps") or 24.0),
        timeline_start_frame=int(snap.get("timeline_start_frame") or 0),
        timeline_end_frame=int(snap.get("timeline_end_frame") or 0),
        timeline_duration_sec=round(max(0.0, float(snap.get("timeline_duration_sec") or 0.0)), 3),
        video_track_count=max(1, int(snap.get("video_track_count") or len(tracks) or 1)),
        tracks=tracks,
        clips=visible_clips,
        settings=settings,
        matched_clip=matched,
        shift_plan=shift_plan,
    )


@router.get("/preview-media")
async def stream_wallpaper_preview_media(
    path: str = Query(..., description="Absolute local path to a video file for HTML5 preview"),
) -> FileResponse:
    """Serve a local disk-backed wallpaper clip or cached Compound Clip preview MP4."""
    resolved = Path(path).expanduser().resolve()
    if resolved.suffix.lower() not in ALLOWED_PREVIEW_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported video preview file extension.")
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Preview video file not found on disk.")

    media_type, _ = mimetypes.guess_type(str(resolved))
    return FileResponse(
        path=str(resolved),
        media_type=media_type or "video/mp4",
        filename=resolved.name,
    )


@router.post("/import-local", response_model=WallpaperImportLocalResponse)
async def import_local_wallpaper(
    payload: WallpaperImportLocalRequest,
) -> WallpaperImportLocalResponse:
    """Import a local macOS video file into Resolve Media Pool for V1 wallpaper use."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    local_path = Path(payload.file_path).expanduser().resolve()
    if not local_path.is_file():
        raise HTTPException(status_code=404, detail=f"Local file not found: {local_path}")

    try:
        res = await bridge_manager.execute_command(
            "import_wallpaper_local",
            {
                "filePath": str(local_path),
                "binName": payload.bin_name.strip() or "SilenceCut Wallpaper",
            },
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    clip_raw = res.get("clip")
    clip = normalize_clip_from_bridge(clip_raw) if isinstance(clip_raw, dict) else None

    if payload.set_as_default and clip is not None:
        settings = load_wallpaper_settings()
        settings.default_clip_name = clip.name
        save_wallpaper_settings(settings)

    return WallpaperImportLocalResponse(
        clip=clip,
        bridge_result=res,
        message=(
            f"Imported '{clip.name}' into Media Pool ({clip.bin_path})."
            if clip
            else f"Imported '{local_path.name}' into Media Pool."
        ),
    )


@router.post("/render-preview", response_model=WallpaperRenderPreviewResponse)
async def render_compound_clip_preview(
    payload: WallpaperRenderPreviewRequest,
) -> WallpaperRenderPreviewResponse:
    """Render (or reuse cached) lightweight MP4 preview for a Resolve Compound Clip."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    preview_dir = get_project_media_dir("wallpaper_preview")
    custom_name = make_compound_preview_filename(payload.clip_name, payload.clip_media_id)

    for ext in (".mp4", ".mov"):
        existing = preview_dir / f"{custom_name}{ext}"
        if existing.is_file() and existing.stat().st_size > 1024:
            url = build_preview_url(str(existing))
            if url:
                return WallpaperRenderPreviewResponse(
                    clip_name=payload.clip_name,
                    preview_url=url,
                    preview_path=str(existing),
                    cached=True,
                    message=f"Loaded cached preview for '{payload.clip_name}'.",
                )

    try:
        res = await bridge_manager.execute_command(
            "render_wallpaper_preview",
            {
                "clipName": payload.clip_name.strip(),
                "clipMediaId": payload.clip_media_id.strip(),
                "outputDir": str(preview_dir),
                "customName": custom_name,
                "maxDurationSec": float(payload.max_duration_sec),
                "width": 640,
                "height": 360,
            },
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    rendered_path = str(res.get("rendered_path") or "").strip()
    url = build_preview_url(rendered_path)
    if not url:
        raise HTTPException(
            status_code=502,
            detail=f"Resolve finished rendering preview, but file was not found at '{rendered_path}'.",
        )

    return WallpaperRenderPreviewResponse(
        clip_name=str(res.get("clip_name") or payload.clip_name),
        preview_url=url,
        preview_path=rendered_path,
        duration_sec=round(float(res.get("duration_sec") or 0.0), 3),
        cached=False,
        message=f"Rendered preview for Compound Clip '{payload.clip_name}'.",
    )


@router.post("/apply", response_model=WallpaperApplyResponse)
async def apply_wallpaper_bg(payload: WallpaperApplyRequest) -> WallpaperApplyResponse:
    """Shift existing tracks +1 (if needed), tile wallpaper video-only on V1 to timeline end, and lock V1."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    settings = load_wallpaper_settings()
    target_name = payload.clip_name.strip() or settings.default_clip_name.strip()
    if not target_name and not payload.clip_media_id.strip():
        raise HTTPException(
            status_code=400,
            detail="Please choose a wallpaper clip or set a Default Wallpaper Clip Name first.",
        )

    bridge_payload = {
        "clipName": target_name,
        "clipMediaId": payload.clip_media_id.strip(),
        "smartShift": bool(payload.smart_shift),
        "lockV1": bool(payload.lock_v1),
        "videoOnly": True,
        "replaceExistingV1": payload.replace_existing_v1,
    }

    try:
        res = await bridge_manager.execute_command("apply_wallpaper_bg", bridge_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    resolved_name = str(res.get("clip_name") or target_name)
    if payload.save_as_default and resolved_name:
        settings.default_clip_name = resolved_name
        settings.lock_v1 = bool(payload.lock_v1)
        settings.smart_shift = bool(payload.smart_shift)
        save_wallpaper_settings(settings)
    elif resolved_name:
        # Track in recent names without overwriting user's explicit default
        settings.recent_clip_names = [resolved_name, *settings.recent_clip_names]
        save_wallpaper_settings(settings)

    tiles = int(res.get("tiles_placed") or 0)
    shifted_tracks = bool(res.get("shifted_tracks", False))
    shifted_clips = int(res.get("shifted_clips") or 0)
    replaced = bool(res.get("replaced_existing_v1", False))
    v1_locked = bool(res.get("v1_locked", payload.lock_v1))
    tl_dur = round(float(res.get("timeline_duration_sec") or 0.0), 2)

    parts = [f"Placed {tiles} video-only tile(s) of '{resolved_name}' on Track V1 ({tl_dur:.1f}s)"]
    if shifted_tracks:
        parts.append(f"shifted {shifted_clips} existing clip(s) up by +1 track")
    elif replaced:
        parts.append("re-tiled existing V1 wallpaper cleanly")
    if v1_locked:
        parts.append("locked Track V1")

    return WallpaperApplyResponse(
        clip_name=resolved_name,
        tiles_placed=tiles,
        shifted_tracks=shifted_tracks,
        shifted_clips=shifted_clips,
        replaced_existing_v1=replaced,
        v1_locked=v1_locked,
        timeline_duration_sec=tl_dur,
        bridge_result=res,
        message=", ".join(parts) + " (zero re-encoding, saved in Resolve).",
    )


@router.post("/remove", response_model=WallpaperRemoveResponse)
async def remove_wallpaper_bg(payload: WallpaperRemoveRequest) -> WallpaperRemoveResponse:
    """Unlock V1, remove V1 wallpaper clips, and optionally un-shift tracks back down by -1."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    settings = load_wallpaper_settings()
    target_name = payload.clip_name.strip() or settings.default_clip_name.strip()

    try:
        res = await bridge_manager.execute_command(
            "remove_wallpaper_bg",
            {
                "clipName": target_name,
                "unshiftTracks": bool(payload.unshift_tracks),
                "unlockV1": bool(payload.unlock_v1),
            },
        )
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    removed = int(res.get("removed_clips") or 0)
    unshifted = bool(res.get("unshifted_tracks", False))
    unlocked = bool(res.get("v1_unlocked", payload.unlock_v1))
    msg = (
        f"Removed {removed} wallpaper clip(s) from Track V1"
        + (" and shifted tracks back down" if unshifted else "")
        + "."
        if removed > 0
        else "No wallpaper clips found on Track V1."
    )
    return WallpaperRemoveResponse(
        removed_clips=removed,
        unshifted_tracks=unshifted,
        v1_unlocked=unlocked,
        bridge_result=res,
        message=msg,
    )
