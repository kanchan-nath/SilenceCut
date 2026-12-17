"""FastAPI routes for the SilenceCut Screen Zoom & Pan Focus Animator (Tab 20)."""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app.bridge.manager import bridge_manager
from app.core.frame_mask_engine import (
    ensure_base_fusion_comp,
    is_readable_local_file,
    is_still_image_path,
    strip_timeline_letterbox_jpg,
)
from app.core.media_storage import get_project_media_dir
from app.core.screen_focus_engine import (
    SCREEN_FOCUS_PRESETS,
    SCREEN_FOCUS_SFX_PRESETS,
    _synthesize_whoosh_wav,
    build_screen_focus_lua_payload,
    ensure_screen_focus_sfx_files,
)
from app.core.screen_focus_schemas import (
    ScreenFocusApplyRequest,
    ScreenFocusApplyResponse,
    ScreenFocusClipInfo,
    ScreenFocusContextResponse,
    ScreenFocusPresetsResponse,
    ScreenFocusPreviewRequest,
    ScreenFocusPreviewResponse,
    ScreenFocusRemoveRequest,
    ScreenFocusRemoveResponse,
    ScreenFocusUploadResponse,
    ScreenFocusVideoPreviewRequest,
    ScreenFocusVideoPreviewResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/screen-focus", tags=["screen-focus"])

_ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def _build_unpad_crop_vf(
    media_path: Path,
    source_width: int | None,
    source_height: int | None,
    default_width: int = 1280,
    default_height: int = 720,
) -> str | None:
    """Return an FFmpeg even-dimension crop filter to strip synthetic Resolve pillarbox/letterbox bars."""
    if not source_width or not source_height or source_width <= 0 or source_height <= 0:
        return None
    if not media_path.is_file():
        return None

    img_w = max(16, int(default_width))
    img_h = max(16, int(default_height))
    ffprobe = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
    if Path(ffprobe).exists():
        probe = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=s=x:p=0",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            raw_dims = probe.stdout.strip().splitlines()[0]
            if "x" in raw_dims:
                try:
                    pw, ph = raw_dims.split("x", 1)
                    if int(pw) > 0 and int(ph) > 0:
                        img_w, img_h = int(pw), int(ph)
                except ValueError:
                    pass

    img_aspect = img_w / max(1.0, float(img_h))
    src_aspect = float(source_width) / max(1.0, float(source_height))
    if abs(src_aspect - img_aspect) <= 0.01:
        return None

    if src_aspect < img_aspect:
        crop_w = max(16, min(img_w, int(round(img_h * src_aspect))))
        if crop_w > 16 and crop_w % 2 == 1:
            crop_w -= 1
        crop_h = img_h - (img_h % 2)
        x_off = max(0, (img_w - crop_w) // 2)
        y_off = 0
    else:
        crop_w = img_w - (img_w % 2)
        crop_h = max(16, min(img_h, int(round(img_w / src_aspect))))
        if crop_h > 16 and crop_h % 2 == 1:
            crop_h -= 1
        x_off = 0
        y_off = max(0, (img_h - crop_h) // 2)

    if crop_w >= img_w and crop_h >= img_h:
        return None
    return f"crop={crop_w}:{crop_h}:{x_off}:{y_off}"


def _sf_media_dir() -> Path:
    return get_project_media_dir("screen_focus")


@router.get("/presets", response_model=ScreenFocusPresetsResponse)
async def list_screen_focus_presets() -> ScreenFocusPresetsResponse:
    return ScreenFocusPresetsResponse(
        focus_presets=SCREEN_FOCUS_PRESETS,
        sfx_presets=SCREEN_FOCUS_SFX_PRESETS,
    )


@router.get("/sfx-preview/{preset_id}")
async def stream_sfx_preview(preset_id: str) -> FileResponse:
    valid_ids = {p.id for p in SCREEN_FOCUS_SFX_PRESETS if p.id != "none"}
    if preset_id not in valid_ids:
        raise HTTPException(status_code=404, detail="Unknown SFX preset.")
    sfx_dir = _sf_media_dir() / "sfx_preview"
    wav_path = sfx_dir / f"preview_{preset_id}.wav"
    if not wav_path.is_file():
        _synthesize_whoosh_wav(
            wav_path,
            preset_id=preset_id,
            phase="zoom_in",
            duration_sec=0.55,
            volume_db=-4.0,
        )
    return FileResponse(
        path=str(wav_path),
        media_type="audio/wav",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@router.get("/context", response_model=ScreenFocusContextResponse)
async def get_screen_focus_context(
    track_index: int = Query(default=2, ge=1, le=16),
    audio_track_index: int = Query(default=3, ge=1, le=16),
) -> ScreenFocusContextResponse:
    if not bridge_manager.is_connected():
        return ScreenFocusContextResponse(
            connected=False,
            track_index=track_index,
            audio_track_index=audio_track_index,
        )

    try:
        snap = await bridge_manager.execute_command(
            "get_screen_focus_context",
            {"track_index": track_index, "audio_track_index": audio_track_index},
        )
    except Exception as exc:
        logger.warning("get_screen_focus_context bridge call failed: %s", exc)
        raise HTTPException(status_code=502, detail=f"Resolve bridge error: {exc}") from exc

    raw_items = snap.get("items") or []
    clips: list[ScreenFocusClipInfo] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        tl_start = float(raw.get("tl_start", 0.0))
        tl_end = float(raw.get("tl_end", tl_start))
        clips.append(
            ScreenFocusClipInfo(
                clip_index=int(raw.get("clip_index", len(clips))),
                name=str(raw.get("name", f"Clip {len(clips) + 1}")),
                file_path=str(raw.get("file_path", "")),
                tl_start=tl_start,
                tl_end=tl_end,
                source_start_sec=float(raw.get("source_start_sec", 0.0) or 0.0),
                source_width=int(raw["source_width"]) if raw.get("source_width") else None,
                source_height=int(raw["source_height"]) if raw.get("source_height") else None,
                duration_sec=max(0.0, tl_end - tl_start),
                in_marked_range=bool(raw.get("in_marked_range", True)),
                has_screen_focus=bool(raw.get("has_screen_focus", False)),
            )
        )

    return ScreenFocusContextResponse(
        connected=True,
        project_name=str(snap.get("project_name", "")),
        timeline_name=str(snap.get("timeline_name", "")),
        timeline_fps=float(snap.get("timeline_fps", 24.0) or 24.0),
        timeline_width=int(snap.get("timeline_width", 1920) or 1920),
        timeline_height=int(snap.get("timeline_height", 1080) or 1080),
        track_index=int(snap.get("track_index", track_index) or track_index),
        audio_track_index=int(snap.get("audio_track_index", audio_track_index) or audio_track_index),
        video_track_count=int(snap.get("video_track_count", 3) or 3),
        audio_track_count=int(snap.get("audio_track_count", 4) or 4),
        playhead_sec=float(snap.get("playhead_sec", 0.0) or 0.0),
        has_mark_in_out=bool(snap.get("has_mark_in_out", False)),
        mark_in_sec=float(snap["mark_in_sec"]) if snap.get("mark_in_sec") is not None else None,
        mark_out_sec=float(snap["mark_out_sec"]) if snap.get("mark_out_sec") is not None else None,
        clips=clips,
    )


@router.post("/upload-image", response_model=ScreenFocusUploadResponse)
async def upload_screen_focus_image(file: UploadFile = File(...)) -> ScreenFocusUploadResponse:
    """Attach a macOS screenshot (PNG/JPG/WEBP) for Screen Focus animation."""
    orig_name = Path(file.filename or "screenshot.png").name
    ext = Path(orig_name).suffix.lower()
    if ext not in _ALLOWED_IMAGE_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported image type '{ext}'. Upload PNG, JPG, or WEBP.",
        )

    uploads_dir = _sf_media_dir() / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in Path(orig_name).stem)[:48]
    dest_name = f"{safe_stem or 'screen'}_{uuid.uuid4().hex[:8]}{ext}"
    dest_path = uploads_dir / dest_name

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    dest_path.write_bytes(content)

    width = None
    height = None
    try:
        from PIL import Image

        with Image.open(dest_path) as im:
            width, height = im.size
    except Exception:
        pass

    cache_v = int(time.time() * 1000)
    return ScreenFocusUploadResponse(
        file_name=dest_name,
        file_path=str(dest_path),
        preview_url=f"/api/screen-focus/asset/uploads/{dest_name}?v={cache_v}",
        width=width,
        height=height,
    )


@router.post("/preview-frame", response_model=ScreenFocusPreviewResponse)
async def extract_screen_focus_preview(req: ScreenFocusPreviewRequest) -> ScreenFocusPreviewResponse:
    """Pull a fresh live frame from DaVinci Resolve for the interactive Screen Focus stage."""
    if not bridge_manager.is_connected():
        raise HTTPException(status_code=503, detail="DaVinci Resolve bridge is not connected.")

    try:
        snap = await bridge_manager.execute_command(
            "get_screen_focus_context",
            {"track_index": req.track_index, "audio_track_index": 3},
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Resolve bridge error: {exc}") from exc

    tl_w = int(snap.get("timeline_width", 1920) or 1920)
    tl_h = int(snap.get("timeline_height", 1080) or 1080)
    playhead = float(snap.get("playhead_sec", 0.0) or 0.0)
    has_mark = bool(snap.get("has_mark_in_out", False))
    mark_in = float(snap["mark_in_sec"]) if snap.get("mark_in_sec") is not None else None
    mark_out = float(snap["mark_out_sec"]) if snap.get("mark_out_sec") is not None else None

    raw_items: list[dict[str, Any]] = [c for c in (snap.get("items") or []) if isinstance(c, dict)]
    if not raw_items:
        raise HTTPException(status_code=404, detail=f"No video clips found on Track V{req.track_index}.")

    chosen = None
    if req.clip_index is not None:
        chosen = next((c for c in raw_items if int(c.get("clip_index", -1)) == req.clip_index), None)
    if chosen is None and req.use_mark_in_out and has_mark:
        chosen = next((c for c in raw_items if bool(c.get("in_marked_range", False))), None)
    if chosen is None:
        chosen = raw_items[0]

    c_start = float(chosen.get("tl_start", 0.0))
    c_end = float(chosen.get("tl_end", c_start + 1.0))
    if req.use_mark_in_out and has_mark and mark_in is not None and mark_out is not None and mark_out > mark_in:
        eff_in = max(c_start, mark_in)
        eff_out = min(c_end, mark_out)
        sample_sec = (eff_in + eff_out) / 2.0 if eff_out > eff_in else (c_start + c_end) / 2.0
    elif c_start <= playhead <= c_end:
        sample_sec = playhead
    else:
        sample_sec = (c_start + c_end) / 2.0

    previews_dir = _sf_media_dir() / "previews"
    previews_dir.mkdir(parents=True, exist_ok=True)
    job_id = uuid.uuid4().hex[:10]
    still_name = f"sf_{job_id}.jpg"
    still_path = previews_dir / still_name

    try:
        res = await bridge_manager.execute_command(
            "export_frame_mask_stills",
            {
                "trackIndex": req.track_index,
                "bgTrackIndex": 0,
                "sampleTimeSec": round(sample_sec, 4),
                "fgPath": str(still_path),
                "bgPath": "",
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Resolve live frame export failed: {exc}") from exc

    if not (res.get("fg_exported") and still_path.is_file() and still_path.stat().st_size > 0):
        raise HTTPException(status_code=500, detail="Resolve did not write the live preview frame.")

    src_w = int(chosen["source_width"]) if chosen.get("source_width") else None
    src_h = int(chosen["source_height"]) if chosen.get("source_height") else None
    await asyncio.to_thread(strip_timeline_letterbox_jpg, still_path, src_w, src_h, tl_w, tl_h)

    cache_v = int(time.time() * 1000)
    return ScreenFocusPreviewResponse(
        job_id=job_id,
        timeline_width=tl_w,
        timeline_height=tl_h,
        sample_time_sec=round(sample_sec, 3),
        clip_name=str(chosen.get("name", f"Clip V{req.track_index}")),
        preview_url=f"/api/screen-focus/asset/previews/{still_name}?v={cache_v}",
    )


@router.post("/preview-video", response_model=ScreenFocusVideoPreviewResponse)
async def extract_screen_focus_video_preview(
    req: ScreenFocusVideoPreviewRequest,
) -> ScreenFocusVideoPreviewResponse:
    """Extract the exact marked clip segment as a fast, video-only (no audio) MP4 for scrubbing in SilenceCut.

    Supports all 3 timeline clip types automatically:
      1. Local video clip on disk -> instant FFmpeg slice (-an, no audio)
      2. Local still image clip on disk -> instant FFmpeg image-to-video loop (-an)
      3. Compound clip (e.g. multi-image compound clip), generator, or multi-clip range ->
         hardware-accelerated 720p video-only render via Resolve bridge (track solo + auto-restore)
    """
    if not bridge_manager.is_connected():
        raise HTTPException(status_code=503, detail="DaVinci Resolve bridge is not connected.")

    try:
        snap = await bridge_manager.execute_command(
            "get_screen_focus_context",
            {"track_index": req.track_index, "audio_track_index": 3},
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Resolve bridge error: {exc}") from exc

    tl_w = int(snap.get("timeline_width", 1920) or 1920)
    tl_h = int(snap.get("timeline_height", 1080) or 1080)
    fps = float(snap.get("timeline_fps", 24.0) or 24.0)
    has_mark = bool(snap.get("has_mark_in_out", False))
    mark_in = float(snap["mark_in_sec"]) if snap.get("mark_in_sec") is not None else None
    mark_out = float(snap["mark_out_sec"]) if snap.get("mark_out_sec") is not None else None

    raw_items: list[dict[str, Any]] = [c for c in (snap.get("items") or []) if isinstance(c, dict)]
    if not raw_items:
        raise HTTPException(status_code=404, detail=f"No video clips found on Track V{req.track_index}.")

    marked_items = (
        [c for c in raw_items if bool(c.get("in_marked_range", False))]
        if (req.use_mark_in_out and has_mark)
        else raw_items
    )
    chosen = None
    if req.clip_index is not None:
        chosen = next((c for c in raw_items if int(c.get("clip_index", -1)) == req.clip_index), None)
    if chosen is None and marked_items:
        chosen = marked_items[0]
    if chosen is None:
        chosen = raw_items[0]

    c_start = float(chosen.get("tl_start", 0.0))
    c_end = float(chosen.get("tl_end", c_start + 1.0))
    source_start = max(0.0, float(chosen.get("source_start_sec", 0.0) or 0.0))

    if req.use_mark_in_out and has_mark and mark_in is not None and mark_out is not None and mark_out > mark_in:
        if len(marked_items) > 1 and req.clip_index is None:
            eff_in, eff_out = mark_in, mark_out
        else:
            eff_in = max(c_start, mark_in)
            eff_out = min(c_end, mark_out)
            if eff_out <= eff_in:
                eff_in, eff_out = c_start, c_end
    else:
        eff_in, eff_out = c_start, c_end

    seg_dur = max(0.25, eff_out - eff_in)
    src_seek_sec = max(0.0, source_start + max(0.0, eff_in - c_start))

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(ffmpeg_bin).exists():
        raise HTTPException(status_code=500, detail="ffmpeg is not installed on this Mac.")

    previews_dir = _sf_media_dir() / "previews"
    previews_dir.mkdir(parents=True, exist_ok=True)
    job_id = uuid.uuid4().hex[:10]
    vid_name = f"sf_vid_{job_id}.mp4"
    out_path = previews_dir / vid_name

    src_str = str(chosen.get("file_path", "")).strip()
    src_path = Path(src_str) if src_str else None
    is_single_readable_local_file = bool(
        src_path is not None
        and is_readable_local_file(src_path)
        and (req.clip_index is not None or len(marked_items) <= 1)
    )
    even_scale_vf = "scale='trunc(min(1280,iw)/2)*2':-2"
    preview_ready = False
    last_err = ""

    if is_single_readable_local_file and src_path is not None:
        if is_still_image_path(src_path):
            # Tier 2: Readable still image clip on timeline -> fast video loop of exact marked duration
            cmd = [
                ffmpeg_bin,
                "-y",
                "-loop",
                "1",
                "-framerate",
                f"{max(12.0, min(60.0, fps)):.2f}",
                "-i",
                str(src_path),
                "-t",
                f"{seg_dur:.4f}",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "22",
                "-pix_fmt",
                "yuv420p",
                "-vf",
                even_scale_vf,
                "-movflags",
                "+faststart",
                str(out_path),
            ]
        else:
            # Tier 1: Local video clip on disk -> fast FFmpeg slice (video-only, no audio)
            cmd = [
                ffmpeg_bin,
                "-y",
                "-ss",
                f"{src_seek_sec:.4f}",
                "-i",
                str(src_path),
                "-t",
                f"{seg_dur:.4f}",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-vf",
                even_scale_vf,
                "-movflags",
                "+faststart",
                str(out_path),
            ]
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                cmd,
                capture_output=True,
                text=True,
                timeout=90,
            )
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                preview_ready = True
            else:
                last_err = (proc.stderr or "")[-300:]
                logger.warning(
                    "Local FFmpeg Screen Focus preview failed for %s; falling back to Resolve export: %s",
                    src_path.name,
                    last_err,
                )
        except Exception as exc:
            last_err = str(exc)
            logger.warning(
                "Local FFmpeg Screen Focus preview raised for %s; falling back to Resolve export: %s",
                src_path.name,
                exc,
            )

    if not preview_ready:
        # Tier 3: Compound clip (e.g. 5-image compound clip), macOS TCC-protected screenshot
        # (NSIRD_screencaptureui_*), generator, or multi-clip range ->
        # render fast 720p video-only preview via Resolve Deliver bridge
        custom_name = f"sf_resolve_{job_id}"
        rendered_raw: Path | None = None
        try:
            render_res = await bridge_manager.execute_command(
                "export_screen_focus_video_preview",
                {
                    "trackIndex": req.track_index,
                    "markInSec": round(eff_in, 4),
                    "markOutSec": round(eff_out, 4),
                    "outputDir": str(previews_dir),
                    "customName": custom_name,
                },
            )
            candidate = Path(str(render_res.get("video_path", "")).strip())
            if not candidate.is_file() or candidate.stat().st_size == 0:
                matches = sorted(previews_dir.glob(f"{custom_name}*"))
                candidate = matches[0] if matches else candidate
            if candidate.is_file() and candidate.stat().st_size > 0:
                rendered_raw = candidate
        except Exception as exc:
            last_err = f"Resolve video preview render failed: {exc}"
            logger.warning("Resolve export_screen_focus_video_preview failed; trying live-still fallback: %s", exc)

        if rendered_raw is not None:
            # Strip synthetic Resolve 16:9 pillarbox/letterbox bars for non-16:9 screenshots/crops
            # so preview video matches Fusion MediaIn1 1:1 with zero horizontal offset.
            src_w = int(chosen["source_width"]) if chosen.get("source_width") else None
            src_h = int(chosen["source_height"]) if chosen.get("source_height") else None
            crop_vf = await asyncio.to_thread(
                _build_unpad_crop_vf, rendered_raw, src_w, src_h, 1280, 720
            )
            # Ensure browser-safe faststart H.264 MP4 with zero audio
            if rendered_raw.suffix.lower() == ".mp4" and not crop_vf:
                remux_cmd = [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(rendered_raw),
                    "-an",
                    "-c:v",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(out_path),
                ]
            else:
                vf_arg = crop_vf or even_scale_vf
                remux_cmd = [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(rendered_raw),
                    "-an",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-crf",
                    "22",
                    "-pix_fmt",
                    "yuv420p",
                    "-vf",
                    vf_arg,
                    "-movflags",
                    "+faststart",
                    str(out_path),
                ]
            proc = await asyncio.to_thread(
                subprocess.run,
                remux_cmd,
                capture_output=True,
                text=True,
                timeout=90,
            )
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                preview_ready = True
                try:
                    if rendered_raw.resolve() != out_path.resolve():
                        rendered_raw.unlink(missing_ok=True)
                except Exception:
                    pass
            elif rendered_raw.suffix.lower() == ".mp4" and not crop_vf:
                vid_name = rendered_raw.name
                preview_ready = True
            else:
                last_err = (proc.stderr or "")[-300:]

    if not preview_ready:
        # Tier 4: Live still from Resolve -> FFmpeg video loop of exact marked duration
        # Guarantees scrubbable video preview even on macOS sandboxed screenshots or generators
        still_path = previews_dir / f"sf_still_{job_id}.jpg"
        sample_sec = (eff_in + eff_out) / 2.0
        try:
            still_res = await bridge_manager.execute_command(
                "export_frame_mask_stills",
                {
                    "trackIndex": req.track_index,
                    "bgTrackIndex": 0,
                    "sampleTimeSec": round(sample_sec, 4),
                    "fgPath": str(still_path),
                    "bgPath": "",
                },
            )
        except Exception as exc:
            last_err = f"Resolve live-still fallback failed: {exc}"
            still_res = {}

        if still_res.get("fg_exported") and still_path.is_file() and still_path.stat().st_size > 0:
            src_w = int(chosen["source_width"]) if chosen.get("source_width") else None
            src_h = int(chosen["source_height"]) if chosen.get("source_height") else None
            await asyncio.to_thread(
                strip_timeline_letterbox_jpg, still_path, src_w, src_h, tl_w, tl_h
            )
            loop_cmd = [
                ffmpeg_bin,
                "-y",
                "-loop",
                "1",
                "-framerate",
                f"{max(12.0, min(60.0, fps)):.2f}",
                "-i",
                str(still_path),
                "-t",
                f"{seg_dur:.4f}",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "22",
                "-pix_fmt",
                "yuv420p",
                "-vf",
                even_scale_vf,
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            proc = await asyncio.to_thread(
                subprocess.run,
                loop_cmd,
                capture_output=True,
                text=True,
                timeout=90,
            )
            still_path.unlink(missing_ok=True)
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                preview_ready = True
            else:
                last_err = (proc.stderr or "")[-300:]

    if not preview_ready:
        raise HTTPException(
            status_code=500,
            detail=f"Could not generate Screen Focus video preview: {last_err or 'unknown error'}",
        )

    cache_v = int(time.time() * 1000)
    clip_label = (
        f"{chosen.get('name', f'Clip V{req.track_index}')}"
        if (req.clip_index is not None or len(marked_items) <= 1)
        else f"Track V{req.track_index} ({len(marked_items)} clips)"
    )
    return ScreenFocusVideoPreviewResponse(
        job_id=job_id,
        timeline_width=tl_w,
        timeline_height=tl_h,
        fps=fps,
        duration_sec=round(seg_dur, 3),
        segment_start_sec=round(eff_in, 3),
        segment_end_sec=round(eff_out, 3),
        clip_name=clip_label,
        video_url=f"/api/screen-focus/asset/previews/{vid_name}?v={cache_v}",
    )


@router.get("/asset/{folder}/{filename}")
async def stream_screen_focus_asset(folder: str, filename: str) -> FileResponse:
    if folder not in ("uploads", "previews"):
        raise HTTPException(status_code=400, detail="Invalid asset folder.")
    safe_name = Path(filename).name
    target = _sf_media_dir() / folder / safe_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Screen Focus asset not found.")
    ext = target.suffix.lower()
    if ext == ".mp4":
        mime = "video/mp4"
    elif ext == ".png":
        mime = "image/png"
    elif ext == ".webp":
        mime = "image/webp"
    else:
        mime = "image/jpeg"
    return FileResponse(
        path=str(target),
        media_type=mime,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@router.post("/apply", response_model=ScreenFocusApplyResponse)
async def apply_screen_focus(req: ScreenFocusApplyRequest) -> ScreenFocusApplyResponse:
    """Apply Screen Zoom & Pan Focus animation + synced SFX to DaVinci Resolve."""
    if not bridge_manager.is_connected():
        raise HTTPException(status_code=503, detail="DaVinci Resolve bridge is not connected.")

    if req.source_mode == "attached_image":
        if not req.attached_image_path or not Path(req.attached_image_path).is_file():
            raise HTTPException(status_code=400, detail="Attach a valid screenshot/image file first.")

    status = bridge_manager.status()
    fps = float(status.get("timeline_fps") or req.timeline_fps or 24.0)
    sf_dir = _sf_media_dir()
    base_comp_path, export_comp_path = ensure_base_fusion_comp(sf_dir)
    persist_dir = sf_dir / "_vault" / "comps"
    persist_dir.mkdir(parents=True, exist_ok=True)

    # Determine effective segment duration for keyframe & SFX planning
    est_duration = req.duration_sec
    if req.mark_in_sec is not None and req.mark_out_sec is not None and req.mark_out_sec > req.mark_in_sec:
        est_duration = max(0.5, req.mark_out_sec - req.mark_in_sec)

    lua_cfg = build_screen_focus_lua_payload(
        req.params,
        clip_duration_sec=est_duration,
        fps=fps,
        timeline_width=req.timeline_width,
        timeline_height=req.timeline_height,
    )
    kf_plan = lua_cfg["keyframes"]

    sfx_cues = ensure_screen_focus_sfx_files(
        sf_dir / "sfx",
        preset_id=req.params.sfx_preset,
        zoom_in_sec=kf_plan["zoom_in_sec"],
        pan_sec=kf_plan["pan_sec"],
        zoom_out_sec=kf_plan["zoom_out_sec"],
        total_duration_sec=est_duration,
        volume_db=req.params.sfx_volume_db,
        muted=req.params.sfx_muted,
        zoom_in_start_sec=kf_plan["zoom_in_start_sec"],
        pan_start_sec=kf_plan["pan_start_sec"],
        zoom_out_start_sec=kf_plan["zoom_out_start_sec"],
    )

    payload: dict[str, Any] = {
        "sourceMode": req.source_mode,
        "attachedImagePath": req.attached_image_path or "",
        "trackIndex": req.track_index,
        "audioTrackIndex": req.audio_track_index,
        "clipIndices": req.clip_indices,
        "useMarkInOut": req.use_mark_in_out,
        "markInSec": req.mark_in_sec,
        "markOutSec": req.mark_out_sec,
        "durationSec": est_duration,
        "baseCompPath": str(base_comp_path),
        "exportCompPath": str(export_comp_path),
        "persistCompDir": str(persist_dir),
        "sfxCues": sfx_cues,
        **lua_cfg,
    }

    try:
        res = await bridge_manager.execute_command("apply_screen_focus", payload)
    except Exception as exc:
        logger.exception("apply_screen_focus failed")
        raise HTTPException(status_code=500, detail=f"Resolve bridge error: {exc}") from exc

    applied = int(res.get("applied_clips", 0))
    sfx_added = int(res.get("sfx_clips_added", 0))
    return ScreenFocusApplyResponse(
        track_index=req.track_index,
        audio_track_index=req.audio_track_index,
        applied_clips=applied,
        sfx_clips_added=sfx_added,
        project_saved=res.get("project_saved"),
        bridge_result=res,
        message=(
            f"Applied Screen Focus ({req.params.emphasis_mode.replace('_', ' ')}) to "
            f"{applied} clip(s) on V{req.track_index}"
            + (f" + {sfx_added} synced SFX clip(s) on A{req.audio_track_index}." if sfx_added > 0 else ".")
        ),
    )


@router.post("/remove", response_model=ScreenFocusRemoveResponse)
async def remove_screen_focus(req: ScreenFocusRemoveRequest) -> ScreenFocusRemoveResponse:
    """Undo & cleanly remove Screen Focus Fusion nodes and synced SFX clips."""
    if not bridge_manager.is_connected():
        raise HTTPException(status_code=503, detail="DaVinci Resolve bridge is not connected.")

    _, export_comp_path = ensure_base_fusion_comp(_sf_media_dir())
    try:
        res = await bridge_manager.execute_command(
            "remove_screen_focus",
            {
                "trackIndex": req.track_index,
                "audioTrackIndex": req.audio_track_index,
                "clipIndices": req.clip_indices,
                "useMarkInOut": req.use_mark_in_out,
                "markInSec": req.mark_in_sec,
                "markOutSec": req.mark_out_sec,
                "removeAttachedImage": req.remove_attached_image,
                "exportCompPath": str(export_comp_path),
            },
        )
    except Exception as exc:
        logger.exception("remove_screen_focus failed")
        raise HTTPException(status_code=500, detail=f"Resolve bridge error: {exc}") from exc

    removed = int(res.get("removed_clips", 0))
    removed_sfx = int(res.get("removed_sfx_clips", 0))
    return ScreenFocusRemoveResponse(
        track_index=req.track_index,
        removed_clips=removed,
        removed_sfx_clips=removed_sfx,
        project_saved=res.get("project_saved"),
        bridge_result=res,
        message=(
            f"Removed Screen Focus from {removed} clip(s) on V{req.track_index}"
            + (f" and {removed_sfx} synced SFX clip(s)." if removed_sfx > 0 else ".")
        ),
    )
