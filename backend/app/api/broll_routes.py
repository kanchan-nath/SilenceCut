"""FastAPI routes for Tab 7 (Auto B-Roll Timeline Placement)."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.core.broll_engine import (
    VIDEO_EXTENSIONS,
    match_broll_clips,
    parse_broll_manifest,
    probe_video_asset,
    scan_broll_folder,
)
from app.core.media_storage import get_project_media_dir
from app.core.range_scope import fetch_resolve_mark_in_out, filter_items_by_range, resolve_effective_range
from app.core.broll_schemas import (
    BrollApplyRequest,
    BrollApplyResponse,
    BrollFolderScanRequest,
    BrollFolderScanResponse,
    BrollManifestParseRequest,
    BrollManifestParseResponse,
    BrollMatchRequest,
    BrollMatchResponse,
)

router = APIRouter(prefix="/api/broll", tags=["broll"])

_MIME_BY_EXT = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
}


@router.post("/parse-manifest", response_model=BrollManifestParseResponse)
async def parse_manifest(payload: BrollManifestParseRequest) -> BrollManifestParseResponse:
    """Parse pasted JSON text (or markdown-fenced JSON) into normalized B-roll entries."""
    try:
        return parse_broll_manifest(payload.raw_json)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/upload-manifest")
async def upload_manifest(file: UploadFile = File(...)) -> dict:
    """Parse an uploaded .json manifest file and return both parsed entries and raw text."""
    raw_bytes = await file.read()
    try:
        raw_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Manifest file must be UTF-8 encoded JSON.") from exc

    try:
        parsed = parse_broll_manifest(raw_text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "filename": Path(file.filename or "broll_timeline.json").name,
        "raw_json": raw_text,
        "manifest": parsed.model_dump(),
    }


@router.post("/scan-folder", response_model=BrollFolderScanResponse)
async def scan_folder(payload: BrollFolderScanRequest) -> BrollFolderScanResponse:
    """Scan a local macOS folder path for B-roll video files."""
    try:
        return scan_broll_folder(payload.folder_path)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/pick-folder")
async def pick_folder() -> dict:
    """Open macOS native Finder folder chooser so the user can select their B-roll folder directly."""
    try:
        proc = subprocess.run(
            [
                "osascript",
                "-e",
                'POSIX path of (choose folder with prompt "Select your B-Roll Videos Folder")',
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=501,
            detail="Native folder picker is only available on macOS. Paste the folder path or drag-and-drop videos instead.",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=408, detail="Folder picker timed out.") from exc

    if proc.returncode != 0:
        stderr = (proc.stderr or "").lower()
        if "user canceled" in stderr or "-128" in stderr:
            return {"cancelled": True, "scan": None}
        raise HTTPException(
            status_code=500,
            detail=f"Failed to open macOS folder picker: {(proc.stderr or 'unknown error').strip()}",
        )

    chosen_path = (proc.stdout or "").strip()
    if not chosen_path:
        return {"cancelled": True, "scan": None}

    try:
        scan = scan_broll_folder(chosen_path)
    except (FileNotFoundError, NotADirectoryError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"cancelled": False, "scan": scan.model_dump()}


@router.post("/upload-videos", response_model=BrollFolderScanResponse)
async def upload_videos(files: list[UploadFile] = File(...)) -> BrollFolderScanResponse:
    """Accept dragged-and-dropped folder or multi-video uploads and probe them locally."""
    if not files:
        raise HTTPException(status_code=400, detail="No files uploaded.")

    session_dir = get_project_media_dir("broll_uploads", uuid.uuid4().hex[:10])

    saved_paths: list[Path] = []
    skipped_non_video = 0

    for upload in files:
        safe_name = Path(upload.filename or "").name
        if not safe_name or safe_name.startswith("."):
            continue
        if Path(safe_name).suffix.lower() not in VIDEO_EXTENSIONS:
            skipped_non_video += 1
            continue

        dest = session_dir / safe_name
        # Avoid overwriting if duplicate basenames appear in nested folders
        counter = 1
        while dest.exists():
            dest = session_dir / f"{Path(safe_name).stem}_{counter}{Path(safe_name).suffix}"
            counter += 1

        with dest.open("wb") as out_f:
            shutil.copyfileobj(upload.file, out_f)
        saved_paths.append(dest)

    saved_paths.sort(key=lambda p: p.name.lower())
    videos = [probe_video_asset(p) for p in saved_paths]
    warnings: list[str] = []
    if skipped_non_video > 0:
        warnings.append(f"Skipped {skipped_non_video} non-video file(s) from the dropped folder.")
    if not videos:
        warnings.append("No supported video files (.mp4, .mov, .mkv, .webm, .m4v) were found in the upload.")

    return BrollFolderScanResponse(
        folder_path=str(session_dir),
        source_type="uploaded_batch",
        total_videos=len(videos),
        videos=videos,
        warnings=warnings,
    )


@router.post("/match", response_model=BrollMatchResponse)
async def match_manifest_to_videos(payload: BrollMatchRequest) -> BrollMatchResponse:
    """Match parsed B-roll manifest entries against local video assets."""
    clips = list(payload.clips)
    if payload.use_mark_in_out:
        try:
            r_in, r_out = resolve_effective_range(True, payload.mark_in_sec, payload.mark_out_sec)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        clips = filter_items_by_range(clips, r_in, r_out, start_key="start_sec", end_key="end_sec", mode="start_in_range")
    return match_broll_clips(
        clips,
        payload.videos,
        allow_order_fallback=payload.allow_order_fallback,
        trim_to_end=payload.trim_to_end,
        prevent_overlap=payload.prevent_overlap,
        manual_overrides=payload.manual_overrides,
    )


@router.get("/video-preview")
async def preview_local_video(path: str = Query(..., min_length=1)) -> FileResponse:
    """Stream a local B-roll video file for inline browser preview."""
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Video file not found: {target.name}")
    ext = target.suffix.lower()
    if ext not in VIDEO_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Only video files can be previewed here.")
    return FileResponse(target, media_type=_MIME_BY_EXT.get(ext, "video/mp4"))


@router.post("/apply", response_model=BrollApplyResponse)
async def apply_broll_to_resolve(payload: BrollApplyRequest) -> BrollApplyResponse:
    """Import matched B-roll clips into Resolve MediaPool and place them at exact timestamps."""
    r_in, r_out = None, None
    if payload.use_mark_in_out:
        snap_in, snap_out = None, None
        if (payload.mark_in_sec is None or payload.mark_out_sec is None) and bridge_manager.is_connected():
            try:
                mk = await fetch_resolve_mark_in_out(bridge_manager)
                if mk.get("has_mark_in_out"):
                    snap_in = mk.get("mark_in_sec")
                    snap_out = mk.get("mark_out_sec")
            except (BridgeUnavailableError, BridgeExecutionError):
                pass
        try:
            r_in, r_out = resolve_effective_range(True, payload.mark_in_sec, payload.mark_out_sec, snap_in, snap_out)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    target_clips = list(payload.clips)
    if r_in is not None and r_out is not None:
        target_clips = filter_items_by_range(target_clips, r_in, r_out, start_key="start_sec", end_key="start_sec", mode="start_in_range")

    missing = [c.file_path for c in target_clips if not Path(c.file_path).is_file()]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Missing local video file(s): {', '.join(Path(m).name for m in missing[:3])}",
        )

    include_audio = payload.audio_mode == "include_sfx"
    clips_out = [
        {
            "id": clip.id,
            "title": clip.title,
            "filePath": str(Path(clip.file_path).resolve()),
            "offsetSec": round(clip.start_sec, 4),
            "targetDurationSec": round(clip.target_duration_sec, 4) if clip.target_duration_sec else None,
            "sourceDurationSec": round(clip.source_duration_sec, 4),
            "sourceFps": clip.source_fps,
            "hasAudio": clip.has_audio,
            "style": clip.style,
            "spokenCue": clip.spoken_cue,
        }
        for clip in sorted(target_clips, key=lambda c: (c.start_sec, c.id))
    ]

    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "videoTrackIndex": payload.video_track_index,
        "audioTrackIndex": payload.audio_track_index,
        "includeAudio": include_audio,
        "addMarkers": payload.add_markers,
        "replaceExisting": payload.replace_existing,
        "useMarkInOut": payload.use_mark_in_out,
        "markInSec": r_in,
        "markOutSec": r_out,
        "clips": clips_out,
    }

    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    try:
        bridge_result = await bridge_manager.execute_command("apply_broll", resolve_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        if "Unsupported bridge action: apply_broll" in str(exc):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Placing Auto B-Roll requires the updated SilenceCut.lua bridge. "
                    "Run scripts/install.sh and relaunch Workspace > Scripts > SilenceCut in Resolve."
                ),
            ) from exc
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return BrollApplyResponse(
        dispatched=True,
        requested_clips=len(clips_out),
        resolve_payload=resolve_payload,
        bridge_result=bridge_result,
    )
