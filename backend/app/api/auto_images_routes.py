"""FastAPI routes for Step 19 (Auto Images Timeline Placement + Green Screen Removal)."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.config import TEMP_ROOT
from app.core.auto_images_engine import (
    DEFAULT_CHROMA_KEY_HEX,
    IMAGE_EXTENSIONS,
    MAX_STILL_DURATION_SEC,
    match_auto_images,
    normalize_chroma_hex,
    parse_auto_images_manifest,
    parse_hex_rgb,
    prekey_image_to_transparent_png,
    probe_image_asset,
    scan_auto_images_folder,
)
from app.core.auto_images_schemas import (
    AutoImageApplyRequest,
    AutoImageApplyResponse,
    AutoImageFolderScanRequest,
    AutoImageFolderScanResponse,
    AutoImageManifestParseRequest,
    AutoImageManifestParseResponse,
    AutoImageMatchRequest,
    AutoImageMatchResponse,
)
from app.core.frame_mask_engine import ensure_base_fusion_comp
from app.core.media_storage import get_project_media_dir
from app.core.range_scope import fetch_resolve_mark_in_out, filter_items_by_range, resolve_effective_range

router = APIRouter(prefix="/api/auto-images", tags=["auto-images"])

_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


@router.post("/parse-manifest", response_model=AutoImageManifestParseResponse)
async def parse_manifest(payload: AutoImageManifestParseRequest) -> AutoImageManifestParseResponse:
    """Parse pasted JSON text (or markdown-fenced JSON) into normalized image overlay entries."""
    try:
        return parse_auto_images_manifest(payload.raw_json)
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
        parsed = parse_auto_images_manifest(raw_text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "filename": Path(file.filename or "auto_images_timeline.json").name,
        "raw_json": raw_text,
        "manifest": parsed.model_dump(),
    }


@router.post("/scan-folder", response_model=AutoImageFolderScanResponse)
async def scan_folder(payload: AutoImageFolderScanRequest) -> AutoImageFolderScanResponse:
    """Scan a local macOS folder path for image files."""
    try:
        return await asyncio.to_thread(scan_auto_images_folder, payload.folder_path)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/pick-folder")
async def pick_folder() -> dict:
    """Open macOS native Finder folder chooser so the user can select their images folder."""
    def _run_osascript() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "osascript",
                "-e",
                'POSIX path of (choose folder with prompt "Select your Overlay Images Folder")',
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    try:
        proc = await asyncio.to_thread(_run_osascript)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=501,
            detail="Native folder picker is only available on macOS. Paste the folder path or drag-and-drop images instead.",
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
        scan = await asyncio.to_thread(scan_auto_images_folder, chosen_path)
    except (FileNotFoundError, NotADirectoryError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"cancelled": False, "scan": scan.model_dump()}


@router.post("/upload-images", response_model=AutoImageFolderScanResponse)
async def upload_images(files: list[UploadFile] = File(...)) -> AutoImageFolderScanResponse:
    """Accept dragged-and-dropped folder or multi-image uploads and store them persistently."""
    if not files:
        raise HTTPException(status_code=400, detail="No files uploaded.")

    session_dir = get_project_media_dir("auto_images_uploads", uuid.uuid4().hex[:10])
    saved_paths: list[Path] = []
    skipped_non_image = 0

    for upload in files:
        safe_name = Path(upload.filename or "").name
        if not safe_name or safe_name.startswith("."):
            continue
        if Path(safe_name).suffix.lower() not in IMAGE_EXTENSIONS:
            skipped_non_image += 1
            continue

        dest = session_dir / safe_name
        counter = 1
        while dest.exists():
            dest = session_dir / f"{Path(safe_name).stem}_{counter}{Path(safe_name).suffix}"
            counter += 1

        with dest.open("wb") as out_f:
            shutil.copyfileobj(upload.file, out_f)
        saved_paths.append(dest)

    saved_paths.sort(key=lambda p: p.name.lower())
    images = [probe_image_asset(p) for p in saved_paths]
    warnings: list[str] = []
    if skipped_non_image > 0:
        warnings.append(f"Skipped {skipped_non_image} non-image file(s) from the dropped folder.")
    if not images:
        warnings.append("No supported image files (.png, .jpg, .jpeg, .webp, .tif) were found in the upload.")

    return AutoImageFolderScanResponse(
        folder_path=str(session_dir),
        source_type="uploaded_batch",
        total_images=len(images),
        images=images,
        warnings=warnings,
    )


@router.post("/match", response_model=AutoImageMatchResponse)
async def match_manifest_to_images(payload: AutoImageMatchRequest) -> AutoImageMatchResponse:
    """Match parsed image manifest entries against local image assets (capped <=5s, clamped overlaps)."""
    clips = list(payload.clips)
    if payload.use_mark_in_out:
        try:
            r_in, r_out = resolve_effective_range(True, payload.mark_in_sec, payload.mark_out_sec)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        clips = filter_items_by_range(clips, r_in, r_out, start_key="start_sec", end_key="start_sec", mode="start_in_range")
    return match_auto_images(
        clips,
        payload.images,
        allow_order_fallback=payload.allow_order_fallback,
        max_duration_sec=payload.max_duration_sec,
        prevent_overlap=payload.prevent_overlap,
        manual_overrides=payload.manual_overrides,
    )


@router.get("/image-preview")
async def preview_local_image(
    path: str = Query(..., min_length=1),
    keyed: bool = Query(default=False),
    chroma_key_hex: str = Query(default=DEFAULT_CHROMA_KEY_HEX),
    similarity: float = Query(default=0.22, ge=0.01, le=0.6),
    blend: float = Query(default=0.08, ge=0.0, le=0.4),
) -> FileResponse:
    """Stream a local image file (optionally pre-keyed to transparent RGBA PNG) for browser preview."""
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Image file not found: {target.name}")
    ext = target.suffix.lower()
    if ext not in IMAGE_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Only image files can be previewed here.")

    if keyed:
        out_dir = get_project_media_dir("auto_images", "prekeyed")
        try:
            keyed_path = await asyncio.to_thread(
                prekey_image_to_transparent_png,
                target,
                out_dir,
                chroma_key_hex=chroma_key_hex,
                similarity=similarity,
                blend=blend,
            )
            return FileResponse(keyed_path, media_type="image/png")
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    return FileResponse(target, media_type=_MIME_BY_EXT.get(ext, "image/png"))


def _prekey_batch(
    paths: list[Path],
    out_dir: Path,
    chroma_key_hex: str,
    similarity: float,
    blend: float,
) -> dict[str, Path]:
    """Pre-key unique image paths concurrently (up to 4 workers) for fast M2 throughput."""
    unique_paths = list(dict.fromkeys(paths))
    results: dict[str, Path] = {}
    if not unique_paths:
        return results

    with ThreadPoolExecutor(max_workers=min(4, len(unique_paths))) as pool:
        futures = {
            pool.submit(
                prekey_image_to_transparent_png,
                p,
                out_dir,
                chroma_key_hex=chroma_key_hex,
                similarity=similarity,
                blend=blend,
            ): p
            for p in unique_paths
        }
        for fut, orig in futures.items():
            results[str(orig)] = fut.result()
    return results


@router.post("/apply", response_model=AutoImageApplyResponse)
async def apply_auto_images_to_resolve(payload: AutoImageApplyRequest) -> AutoImageApplyResponse:
    """Import matched images into Resolve MediaPool and place them at exact timestamps on the chosen video track."""
    if not bridge_manager.is_connected():
        raise HTTPException(
            status_code=503,
            detail="DaVinci Resolve bridge is not connected. Launch Workspace > Scripts > SilenceCut first.",
        )

    r_in, r_out = None, None
    if payload.use_mark_in_out:
        snap_in, snap_out = None, None
        if payload.mark_in_sec is None or payload.mark_out_sec is None:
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
            detail=f"Missing local image file(s): {', '.join(Path(m).name for m in missing[:3])}",
        )

    norm_hex = normalize_chroma_hex(payload.chroma_key_hex)
    rgb = parse_hex_rgb(norm_hex)
    sorted_clips = sorted(target_clips, key=lambda c: (c.start_sec, c.id))

    prekeyed_map: dict[str, Path] = {}
    if payload.green_screen_mode == "prekey_png":
        out_dir = get_project_media_dir("auto_images", "prekeyed")
        unique_sources = [Path(c.file_path).expanduser().resolve() for c in sorted_clips]
        try:
            prekeyed_map = await asyncio.to_thread(
                _prekey_batch,
                unique_sources,
                out_dir,
                norm_hex,
                payload.key_similarity,
                payload.key_blend,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Green screen pre-keying failed: {exc}") from exc

    base_comp_path = ""
    export_comp_path = ""
    if payload.green_screen_mode == "resolve_deltakeyer":
        tpl_dir = TEMP_ROOT / "fusion_templates"
        base_p, export_p = await asyncio.to_thread(ensure_base_fusion_comp, tpl_dir)
        base_comp_path = str(base_p)
        export_comp_path = str(export_p)

    clips_out = []
    for clip in sorted_clips:
        resolved_orig = Path(clip.file_path).expanduser().resolve()
        final_path = prekeyed_map.get(str(resolved_orig), resolved_orig)
        dur = round(max(0.05, min(MAX_STILL_DURATION_SEC, float(clip.duration_sec))), 4)
        clips_out.append(
            {
                "id": clip.id,
                "title": clip.title,
                "filePath": str(final_path),
                "offsetSec": round(clip.start_sec, 4),
                "durationSec": dur,
                "mode": clip.mode,
                "style": clip.style,
                "animPreset": clip.anim_preset,
                "spokenCue": clip.spoken_cue,
            }
        )

    resolve_payload = {
        "binName": payload.bin_name,
        "timelineFps": payload.timeline_fps,
        "videoTrackIndex": payload.video_track_index,
        "addMarkers": payload.add_markers,
        "replaceExisting": payload.replace_existing,
        "useMarkInOut": payload.use_mark_in_out,
        "markInSec": r_in,
        "markOutSec": r_out,
        "greenScreenMode": payload.green_screen_mode,
        "applyDeltaKeyer": payload.green_screen_mode == "resolve_deltakeyer",
        "chromaKeyHex": norm_hex,
        "chromaKeyRgb": [rgb[0], rgb[1], rgb[2]],
        "baseCompPath": base_comp_path,
        "exportCompPath": export_comp_path,
        "clips": clips_out,
    }

    try:
        bridge_result = await bridge_manager.execute_command("apply_auto_images", resolve_payload)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        if "Unsupported bridge action: apply_auto_images" in str(exc):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Placing Auto Images requires the updated SilenceCut.lua bridge. "
                    "Copy resolve/scripts/SilenceCut.lua to Resolve's Utility scripts folder and relaunch Workspace > Scripts > SilenceCut."
                ),
            ) from exc
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return AutoImageApplyResponse(
        dispatched=True,
        requested_clips=len(clips_out),
        green_screen_mode=payload.green_screen_mode,
        prekeyed_count=len(prekeyed_map),
        resolve_payload=resolve_payload,
        bridge_result=bridge_result,
    )
