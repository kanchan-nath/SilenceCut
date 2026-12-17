"""Frame & Mask engine: built-in presets, Fusion geometry math, and FFmpeg live frame extraction.

Computes aspect-ratio-accurate Fusion RectangleMask/EllipseMask geometry so circles are true 1:1
pixel circles on any timeline resolution (16:9, 9:16, 4K) and macOS 13" screen corner presets
match real Apple display/window curvature.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.core.frame_mask_schemas import FrameMaskParams, FrameMaskPresetInfo

FRAME_MASK_PRESETS: list[FrameMaskPresetInfo] = [
    FrameMaskPresetInfo(
        id="obs_macos_screen",
        name="My OBS macOS Screen",
        category="screen",
        tagline="3840×1080 Right Half · Rounded MacBook Screen",
        description=(
            "Pre-cropped for your 3840×1080 OBS dual-recording: isolates the MacBook Air 13.6\" "
            "screen on the right half (trimming facecam & black pillarbox bars), curves all 4 "
            "corners, and floats it cleanly over your V1 wallpaper with soft drop shadow."
        ),
        params=FrameMaskParams(
            preset_id="obs_macos_screen",
            shape_type="rounded_rect",
            mask_width=1.0,
            mask_height=1.0,
            lock_square=False,
            fit_to_source_aspect=True,
            source_aspect_ratio=round(2560.0 / 1664.0, 5),
            corner_radius_pct=5.5,
            soft_edge=0.0008,
            source_crop_left=0.5337,
            source_crop_right=0.0337,
            source_crop_top=0.0,
            source_crop_bottom=0.0,
            inner_pan_x=0.0,
            inner_pan_y=0.0,
            inner_zoom=1.0,
            pos_x=0.50,
            pos_y=0.50,
            outer_scale=0.86,
            border_enabled=False,
            border_color="#FFFFFF",
            border_width_px=0.0,
            border_opacity=0.22,
            shadow_enabled=True,
            shadow_opacity=0.55,
            shadow_blur=0.055,
            shadow_offset_x=0.0,
            shadow_offset_y=0.016,
            animation_enabled=False,
            animation_style="smooth_zoom",
            pop_in_sec=0.30,
            pop_out_sec=0.25,
        ),
    ),
    FrameMaskPresetInfo(
        id="obs_facecam",
        name="My OBS Facecam",
        category="facecam",
        tagline="3840×1080 Left Half · Circular PiP",
        description=(
            "Pre-cropped for your 3840×1080 OBS dual-recording: isolates the left-half Facecam, "
            "shapes it into a 1:1 circular PiP bubble with white ring, shadow, and smooth pop-in."
        ),
        params=FrameMaskParams(
            preset_id="obs_facecam",
            shape_type="circle",
            mask_width=0.78,
            mask_height=0.78,
            lock_square=True,
            corner_radius_pct=100.0,
            soft_edge=0.001,
            source_crop_left=0.0,
            source_crop_right=0.50,
            source_crop_top=0.0,
            source_crop_bottom=0.0,
            inner_pan_x=0.0,
            inner_pan_y=0.0,
            inner_zoom=1.18,
            pos_x=0.84,
            pos_y=0.76,
            outer_scale=0.34,
            border_enabled=True,
            border_color="#FFFFFF",
            border_width_px=6.0,
            border_opacity=0.95,
            shadow_enabled=True,
            shadow_opacity=0.45,
            shadow_blur=0.035,
            shadow_offset_x=0.0,
            shadow_offset_y=0.015,
            animation_enabled=True,
            animation_style="pop_scale",
            pop_in_sec=0.35,
            pop_out_sec=0.30,
        ),
    ),
    FrameMaskPresetInfo(
        id="circular_facecam",
        name="Circular Facecam",
        category="facecam",
        tagline="1:1 Circle · Bottom-Right PiP",
        description=(
            "True 1:1 circular facecam bubble with a crisp white outline ring, soft drop shadow, "
            "and smooth pop-in animation for screen-recording tutorials."
        ),
        params=FrameMaskParams(
            preset_id="circular_facecam",
            shape_type="circle",
            mask_width=0.78,
            mask_height=0.78,
            lock_square=True,
            corner_radius_pct=100.0,
            soft_edge=0.001,
            inner_pan_x=0.0,
            inner_pan_y=0.0,
            inner_zoom=1.18,
            pos_x=0.84,
            pos_y=0.76,
            outer_scale=0.34,
            border_enabled=True,
            border_color="#FFFFFF",
            border_width_px=6.0,
            border_opacity=0.95,
            shadow_enabled=True,
            shadow_opacity=0.45,
            shadow_blur=0.035,
            shadow_offset_x=0.0,
            shadow_offset_y=0.015,
            animation_enabled=True,
            animation_style="pop_scale",
            pop_in_sec=0.35,
            pop_out_sec=0.30,
        ),
    ),
    FrameMaskPresetInfo(
        id="macos_13_screen",
        name='MacBook Air 13.6"',
        category="screen",
        tagline="2560×1664 · floating rounded screen",
        description=(
            "Calibrated to your MacBook Air 13.6\" (2560×1664) screen aspect and corner curvature: "
            "clean bezel-less rounded corners, 84% floating scale, and soft ambient drop shadow."
        ),
        params=FrameMaskParams(
            preset_id="macos_13_screen",
            shape_type="rounded_rect",
            mask_width=1.0,
            mask_height=1.0,
            lock_square=False,
            fit_to_source_aspect=True,
            source_aspect_ratio=round(2560.0 / 1664.0, 5),
            corner_radius_pct=5.5,
            soft_edge=0.0008,
            inner_pan_x=0.0,
            inner_pan_y=0.0,
            inner_zoom=1.0,
            pos_x=0.50,
            pos_y=0.50,
            outer_scale=0.84,
            border_enabled=False,
            border_color="#FFFFFF",
            border_width_px=0.0,
            border_opacity=0.22,
            shadow_enabled=True,
            shadow_opacity=0.55,
            shadow_blur=0.055,
            shadow_offset_x=0.0,
            shadow_offset_y=0.016,
            animation_enabled=False,
            animation_style="smooth_zoom",
            pop_in_sec=0.30,
            pop_out_sec=0.25,
        ),
    ),
    FrameMaskPresetInfo(
        id="macos_full_bleed",
        name='MacBook 13.6" Full',
        category="screen",
        tagline="100% scale · rounded display corners",
        description=(
            "Keeps your MacBook Air 13.6\" screen recording at full 100% scale while curving the "
            "four outer corners to match your display curvature."
        ),
        params=FrameMaskParams(
            preset_id="macos_full_bleed",
            shape_type="rounded_rect",
            mask_width=1.0,
            mask_height=1.0,
            lock_square=False,
            fit_to_source_aspect=True,
            source_aspect_ratio=round(2560.0 / 1664.0, 5),
            corner_radius_pct=5.5,
            soft_edge=0.0008,
            inner_pan_x=0.0,
            inner_pan_y=0.0,
            inner_zoom=1.0,
            pos_x=0.50,
            pos_y=0.50,
            outer_scale=1.0,
            border_enabled=False,
            border_color="#FFFFFF",
            border_width_px=0.0,
            border_opacity=0.0,
            shadow_enabled=False,
            shadow_opacity=0.0,
            shadow_blur=0.02,
            shadow_offset_x=0.0,
            shadow_offset_y=0.0,
            animation_enabled=False,
            animation_style="none",
            pop_in_sec=0.30,
            pop_out_sec=0.25,
        ),
    ),
    FrameMaskPresetInfo(
        id="elliptical_facecam",
        name="Elliptical Facecam",
        category="facecam",
        tagline="Vertical portrait oval · compact PiP",
        description=(
            "Tall portrait oval framing that focuses tightly on your face and shoulders while "
            "freeing up extra screen real estate."
        ),
        params=FrameMaskParams(
            preset_id="elliptical_facecam",
            shape_type="ellipse",
            mask_width=0.62,
            mask_height=0.84,
            lock_square=False,
            corner_radius_pct=100.0,
            soft_edge=0.001,
            inner_pan_x=0.0,
            inner_pan_y=0.0,
            inner_zoom=1.15,
            pos_x=0.86,
            pos_y=0.74,
            outer_scale=0.36,
            border_enabled=True,
            border_color="#F59E0B",
            border_width_px=5.0,
            border_opacity=0.95,
            shadow_enabled=True,
            shadow_opacity=0.45,
            shadow_blur=0.035,
            shadow_offset_x=0.0,
            shadow_offset_y=0.015,
            animation_enabled=True,
            animation_style="pop_scale",
            pop_in_sec=0.35,
            pop_out_sec=0.30,
        ),
    ),
    FrameMaskPresetInfo(
        id="rounded_square_pip",
        name="macOS Squircle PiP",
        category="facecam",
        tagline="Apple-style rounded square webcam",
        description=(
            "Modern rounded-square facecam overlay inspired by Loom and Apple FaceTime PiP "
            "windows with balanced corner curvature."
        ),
        params=FrameMaskParams(
            preset_id="rounded_square_pip",
            shape_type="rounded_rect",
            mask_width=0.78,
            mask_height=0.78,
            lock_square=True,
            corner_radius_pct=26.0,
            soft_edge=0.001,
            inner_pan_x=0.0,
            inner_pan_y=0.0,
            inner_zoom=1.10,
            pos_x=0.84,
            pos_y=0.76,
            outer_scale=0.34,
            border_enabled=True,
            border_color="#FFFFFF",
            border_width_px=4.0,
            border_opacity=0.85,
            shadow_enabled=True,
            shadow_opacity=0.48,
            shadow_blur=0.04,
            shadow_offset_x=0.0,
            shadow_offset_y=0.016,
            animation_enabled=True,
            animation_style="pop_scale",
            pop_in_sec=0.35,
            pop_out_sec=0.30,
        ),
    ),
    FrameMaskPresetInfo(
        id="vertical_pill_cam",
        name="Capsule / Pill Cam",
        category="creative",
        tagline="Full-radius stadium capsule",
        description=(
            "Sleek stadium pill cutout that works great for energetic commentary overlays "
            "or side-by-side code walkthroughs."
        ),
        params=FrameMaskParams(
            preset_id="vertical_pill_cam",
            shape_type="pill",
            mask_width=0.58,
            mask_height=0.86,
            lock_square=False,
            corner_radius_pct=100.0,
            soft_edge=0.001,
            inner_pan_x=0.0,
            inner_pan_y=0.0,
            inner_zoom=1.20,
            pos_x=0.87,
            pos_y=0.72,
            outer_scale=0.36,
            border_enabled=True,
            border_color="#38BDF8",
            border_width_px=5.0,
            border_opacity=0.90,
            shadow_enabled=True,
            shadow_opacity=0.45,
            shadow_blur=0.035,
            shadow_offset_x=0.0,
            shadow_offset_y=0.015,
            animation_enabled=True,
            animation_style="pop_scale",
            pop_in_sec=0.35,
            pop_out_sec=0.30,
        ),
    ),
]


def hex_to_rgb_floats(hex_color: str) -> tuple[float, float, float]:
    """Convert '#RRGGBB' hex string into normalized (r, g, b) floats in [0.0, 1.0]."""
    raw = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return (1.0, 1.0, 1.0)
    try:
        r = int(raw[0:2], 16) / 255.0
        g = int(raw[2:4], 16) / 255.0
        b = int(raw[4:6], 16) / 255.0
        return (round(r, 4), round(g, 4), round(b, 4))
    except ValueError:
        return (1.0, 1.0, 1.0)


def compute_fusion_mask_payload(
    params: FrameMaskParams,
    timeline_width: int = 1920,
    timeline_height: int = 1080,
    source_width: int | None = None,
    source_height: int | None = None,
) -> dict[str, Any]:
    """Convert UI parameters into exact DaVinci Resolve Fusion node inputs.

    Handles:
    - Aspect-ratio correction so 1:1 circles and squares are true pixel squares on 16:9 / 9:16.
    - Y-axis inversion between HTML Canvas (0=top) and Fusion (0=bottom).
    - Border width conversion from pixels at timeline resolution to Fusion normalized BorderWidth.
    - Guarding built-in 3840×1080 OBS split-crop presets from half-cropping 16:9 single-camera clips.
    """
    w = max(320, int(timeline_width))
    h = max(240, int(timeline_height))
    aspect = w / h

    use_ellipse_tool = params.shape_type in ("circle", "ellipse")

    if use_ellipse_tool:
        # In DaVinci Resolve Fusion, EllipseMask measures BOTH Width and Height in uniform
        # image-width units, so Width == Height ALWAYS draws a true 1:1 pixel circle on both
        # 16:9 (1920x1080) and 9:16 (1080x1920) timelines.
        if params.shape_type == "circle" or params.lock_square:
            if aspect >= 1.0:
                diameter = max(0.10, min(1.0, float(params.mask_height))) / aspect
            else:
                diameter = max(0.10, min(1.0, float(params.mask_width)))
            norm_w = max(0.05, min(1.0, diameter))
            norm_h = norm_w
        else:
            # Ellipse: preserve exact mask_width : mask_height pixel ratio relative to shorter side
            if aspect >= 1.0:
                norm_w = max(0.05, min(1.0, float(params.mask_width) / aspect))
                norm_h = max(0.05, min(1.0, float(params.mask_height) / aspect))
            else:
                norm_w = max(0.05, min(1.0, float(params.mask_width)))
                norm_h = max(0.05, min(1.0, float(params.mask_height)))
    elif params.lock_square:
        # RectangleMask measures Width in frame-width units and Height in frame-height units
        if aspect >= 1.0:
            norm_h = max(0.10, min(1.0, float(params.mask_height)))
            norm_w = max(0.05, min(1.0, norm_h / aspect))
        else:
            norm_w = max(0.10, min(1.0, float(params.mask_width)))
            norm_h = max(0.05, min(1.0, norm_w * aspect))
    elif params.shape_type == "pill":
        # RectangleMask with CornerRadius=1.0: scale relative to shorter dimension
        if aspect >= 1.0:
            norm_h = max(0.10, min(1.0, float(params.mask_height)))
            norm_w = max(0.05, min(1.0, float(params.mask_width) / aspect))
        else:
            norm_w = max(0.10, min(1.0, float(params.mask_width)))
            norm_h = max(0.05, min(1.0, float(params.mask_height) * aspect))
    elif params.fit_to_source_aspect:
        # Fit rounded_rect mask to the real screen recording aspect ratio (default: MacBook Air 13.6" 2560x1664)
        # so the 4 rounded corners hug the actual screen edges on BOTH 16:9 and 9:16 timelines.
        src_aspect = float(params.source_aspect_ratio or (2560.0 / 1664.0))
        if aspect >= src_aspect:
            fit_w = src_aspect / aspect
            fit_h = 1.0
        else:
            fit_w = 1.0
            fit_h = aspect / src_aspect
        norm_w = max(0.10, min(1.0, fit_w * float(params.mask_width)))
        norm_h = max(0.10, min(1.0, fit_h * float(params.mask_height)))
    else:
        # rounded_rect: direct normalized frame coordinates (1.0 x 1.0 = full timeline frame)
        norm_w = max(0.10, min(1.0, float(params.mask_width)))
        norm_h = max(0.10, min(1.0, float(params.mask_height)))

    corner_radius_norm = (
        1.0
        if params.shape_type in ("circle", "ellipse", "pill")
        else round(max(0.0, min(1.0, float(params.corner_radius_pct) / 100.0)), 4)
    )

    # Border width in Fusion mask coordinates (relative to frame width)
    border_width_norm = round(max(0.0, float(params.border_width_px)) / float(w), 5)
    br, bg, bb = hex_to_rgb_floats(params.border_color)

    # Inner pan: +pan_x shifts face right; +pan_y shifts face down (Fusion Y is inverted)
    inner_center_x = round(0.5 + float(params.inner_pan_x), 4)
    inner_center_y = round(0.5 - float(params.inner_pan_y), 4)

    # Outer screen position: UI (0=top..1=bottom) -> Fusion (0=bottom..1=top)
    place_center_x = round(float(params.pos_x), 4)
    place_center_y = round(1.0 - float(params.pos_y), 4)

    # Fusion Shadow.ShadowOffset is an absolute coordinate centered at {0.5, 0.5} (Y upward)
    shadow_center_x = round(0.5 + float(params.shadow_offset_x), 4)
    shadow_center_y = round(0.5 - float(params.shadow_offset_y), 4)

    # Step-1 Source Crop normalization (guarantees at least 5% remaining width/height)
    obs_split_preset = bool((params.preset_id or "").startswith("obs_"))
    c_left = max(0.0, min(0.95, float(getattr(params, "source_crop_left", 0.0) or 0.0)))
    c_right = max(0.0, min(0.95, float(getattr(params, "source_crop_right", 0.0) or 0.0)))
    if c_left + c_right > 0.95:
        overflow = (c_left + c_right) - 0.95
        c_right = max(0.0, c_right - overflow)
        if c_left + c_right > 0.95:
            c_left = max(0.0, 0.95 - c_right)

    c_top = max(0.0, min(0.95, float(getattr(params, "source_crop_top", 0.0) or 0.0)))
    c_bottom = max(0.0, min(0.95, float(getattr(params, "source_crop_bottom", 0.0) or 0.0)))
    if c_top + c_bottom > 0.95:
        overflow = (c_top + c_bottom) - 0.95
        c_bottom = max(0.0, c_bottom - overflow)
        if c_top + c_bottom > 0.95:
            c_top = max(0.0, 0.95 - c_bottom)

    # Built-in OBS 3840x1080 split presets assume an ultrawide 32:9 dual canvas (aspect >= 2.4).
    # Never let them half-crop a standard 16:9 single-camera clip or Compound Clip.
    if (
        obs_split_preset
        and source_width
        and source_height
        and (float(source_width) / max(1.0, float(source_height))) < 2.4
    ):
        c_left = 0.0
        c_right = 0.0
        c_top = 0.0
        c_bottom = 0.0

    source_crop_enabled = (
        c_left > 0.0005 or c_right > 0.0005 or c_top > 0.0005 or c_bottom > 0.0005
    )

    return {
        "fusionMaskTool": "EllipseMask" if use_ellipse_tool else "RectangleMask",
        "shapeType": params.shape_type,
        "maskWidth": round(norm_w, 5),
        "maskHeight": round(norm_h, 5),
        "rawMaskWidth": round(float(params.mask_width), 5),
        "rawMaskHeight": round(float(params.mask_height), 5),
        "fitToSourceAspect": bool(params.fit_to_source_aspect and not use_ellipse_tool and not params.lock_square),
        "sourceAspectRatio": round(float(params.source_aspect_ratio or (2560.0 / 1664.0)), 5),
        "obsSplitPreset": obs_split_preset,
        "sourceCropEnabled": source_crop_enabled,
        "sourceCropLeft": round(c_left, 5),
        "sourceCropRight": round(c_right, 5),
        "sourceCropTop": round(c_top, 5),
        "sourceCropBottom": round(c_bottom, 5),
        "cornerRadius": corner_radius_norm,
        "softEdge": round(float(params.soft_edge), 5),
        "innerCenterX": inner_center_x,
        "innerCenterY": inner_center_y,
        "innerZoom": round(float(params.inner_zoom), 4),
        "placeCenterX": place_center_x,
        "placeCenterY": place_center_y,
        "outerScale": round(float(params.outer_scale), 4),
        "borderEnabled": bool(params.border_enabled and params.border_width_px > 0.1),
        "borderWidth": border_width_norm,
        "borderRGB": [br, bg, bb],
        "borderOpacity": round(float(params.border_opacity), 4),
        "shadowEnabled": bool(params.shadow_enabled and params.shadow_opacity > 0.01),
        "shadowOpacity": round(float(params.shadow_opacity), 4),
        "shadowBlur": round(float(params.shadow_blur), 4),
        "shadowOffsetX": shadow_center_x,
        "shadowOffsetY": shadow_center_y,
        "animationEnabled": bool(params.animation_enabled and params.animation_style != "none"),
        "animationStyle": params.animation_style,
        "popInSec": round(float(params.pop_in_sec), 3),
        "popOutSec": round(float(params.pop_out_sec), 3),
    }


_STILL_IMAGE_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".heic",
    ".heif",
    ".gif",
}


def is_still_image_path(path: Path | str | None) -> bool:
    """Return True if path has a known still image file extension (macOS screenshots, PNG, JPG, HEIC, etc.)."""
    if not path:
        return False
    return Path(str(path)).suffix.lower() in _STILL_IMAGE_EXTENSIONS


def is_readable_local_file(path: Path) -> bool:
    """Return True only if path exists AND this process can actually open/read it (catches macOS TCC/NSIRD EPERM)."""
    try:
        if not path.is_file():
            return False
        with path.open("rb") as fh:
            fh.read(1)
        return True
    except OSError:
        return False


def extract_preview_frame_jpg(
    video_path: Path,
    sample_sec: float,
    output_path: Path,
    max_width: int = 1920,
) -> Path:
    """Extract a single crisp JPEG preview frame from a local video or still image file using FFmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found in PATH.")
    if not is_readable_local_file(video_path):
        raise PermissionError(f"File not readable by local FFmpeg process: {video_path}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    scale_vf = f"scale='min({int(max_width)},iw)':-2"

    if is_still_image_path(video_path):
        # Still images (PNG/JPG/WEBP/HEIC macOS screenshots): never pass -ss seek before -i
        cmd_img = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            scale_vf,
            "-q:v",
            "3",
            str(output_path),
        ]
        proc_img = subprocess.run(cmd_img, capture_output=True, text=True, timeout=20, check=False)
        if proc_img.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0:
            return output_path

        # macOS native sips fallback (handles HEIC/HEIF screenshots seamlessly)
        sips = shutil.which("sips")
        if sips:
            proc_sips = subprocess.run(
                [
                    sips,
                    "-s",
                    "format",
                    "jpeg",
                    "-Z",
                    str(int(max_width)),
                    str(video_path),
                    "--out",
                    str(output_path),
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc_sips.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0:
                return output_path

        raise RuntimeError(
            f"FFmpeg image extraction failed for {video_path.name}: {proc_img.stderr.strip()}"
        )

    seek_sec = max(0.0, float(sample_sec))
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{seek_sec:.3f}",
        "-i",
        str(video_path),
        "-vframes",
        "1",
        "-vf",
        scale_vf,
        "-q:v",
        "3",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    if proc.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
        # Retry at 0.0s in case sample_sec exceeded clip duration
        cmd[cmd.index("-ss") + 1] = "0.000"
        proc2 = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
        if proc2.returncode != 0 or not output_path.is_file():
            raise RuntimeError(
                f"FFmpeg frame extraction failed for {video_path.name}: {proc2.stderr.strip()}"
            )
    return output_path


def strip_timeline_letterbox_jpg(
    image_path: Path,
    source_width: int | None,
    source_height: int | None,
    timeline_width: int = 1920,
    timeline_height: int = 1080,
) -> bool:
    """Strip synthetic pillarbox/letterbox bars added by Resolve's ExportCurrentFrameAsStill.

    Resolve exports timeline-sized stills (e.g. 1920x1080) with black bars around non-16:9
    sources (such as 2940x1912 or 2560x1664 macOS screenshots), whereas Fusion's MediaIn1
    receives the raw un-padded source image. Stripping those synthetic bars makes the
    SilenceCut preview match Fusion MediaIn1 1:1.
    """
    if not source_width or not source_height or source_width <= 0 or source_height <= 0:
        return False
    if not image_path.is_file():
        return False

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg:
        return False

    img_w = max(16, int(timeline_width))
    img_h = max(16, int(timeline_height))
    if ffprobe:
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
                str(image_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if probe.returncode == 0:
            raw_dims = probe.stdout.strip().splitlines()[0] if probe.stdout.strip() else ""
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
        return False

    if src_aspect < img_aspect:
        # Pillarboxed (e.g. 2940x1912 screenshot inside 1920x1080 timeline)
        crop_w = max(16, min(img_w, int(round(img_h * src_aspect))))
        if crop_w > 16 and crop_w % 2 == 1:
            crop_w -= 1
        crop_h = img_h
        x_off = max(0, (img_w - crop_w) // 2)
        y_off = 0
    else:
        # Letterboxed (e.g. 3840x1080 ultrawide clip inside 1920x1080 timeline)
        crop_w = img_w
        crop_h = max(16, min(img_h, int(round(img_w / src_aspect))))
        if crop_h > 16 and crop_h % 2 == 1:
            crop_h -= 1
        x_off = 0
        y_off = max(0, (img_h - crop_h) // 2)

    if crop_w >= img_w and crop_h >= img_h:
        return False

    tmp_path = image_path.with_name(f"{image_path.stem}_unpadded{image_path.suffix}")
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(image_path),
            "-vf",
            f"crop={crop_w}:{crop_h}:{x_off}:{y_off}",
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if proc.returncode == 0 and tmp_path.is_file() and tmp_path.stat().st_size > 0:
        tmp_path.replace(image_path)
        return True
    tmp_path.unlink(missing_ok=True)
    return False


_MINIMAL_RESOLVE_BASE_COMP = """Composition {
\tCurrentTime = 0,
\tRenderRange = { 0, 1000000 },
\tGlobalRange = { 0, 1000000 },
\tTools = ordered() {
\t\tMediaIn1 = MediaIn {
\t\t\tExtentSet = true,
\t\t\tViewInfo = OperatorInfo { Pos = { 55, 49.5 } },
\t\t},
\t\tMediaOut1 = MediaOut {
\t\t\tInputs = {
\t\t\t\tIndex = Input { Value = "0", },
\t\t\t\tInput = Input {
\t\t\t\t\tSourceOp = "MediaIn1",
\t\t\t\t\tSource = "Output",
\t\t\t\t},
\t\t\t},
\t\t\tViewInfo = OperatorInfo { Pos = { 385, 49.5 } },
\t\t},
\t},
}
"""


def ensure_base_fusion_comp(template_dir: Path) -> tuple[Path, Path]:
    """Ensure a valid minimal DaVinci Resolve .comp template and a writable export scratch path exist.

    Works around the DaVinci Resolve scripting API bug where ``TimelineItem:AddFusionComp()``
    creates an unprimed/inactive composition (no Fusion badge, ignored by Edit-page render),
    whereas ``TimelineItem:ImportFusionComp(path)`` + ``LoadFusionCompByName(...)`` creates an
    active, rendering Fusion composition.
    """
    import time

    template_dir.mkdir(parents=True, exist_ok=True)
    base_comp_path = template_dir / "silencecut_base.comp"
    needs_write = True
    if base_comp_path.is_file():
        existing = base_comp_path.read_text(encoding="utf-8")
        if "MediaOut1" in existing and "RenderRange = { 0, 1000000 }" in existing:
            needs_write = False
    if needs_write:
        base_comp_path.write_text(_MINIMAL_RESOLVE_BASE_COMP, encoding="utf-8")

    # Prune old per-operation scratch exports (>10 min old) created by SilenceCut.lua
    cutoff = time.time() - 600.0
    for stale in template_dir.glob("silencecut_export_tmp_*.comp"):
        try:
            if stale.stat().st_mtime < cutoff:
                stale.unlink(missing_ok=True)
        except OSError:
            pass

    export_comp_path = template_dir / "silencecut_export_tmp.comp"
    return base_comp_path, export_comp_path


# ── Persistent Frame & Mask Vault (Bug 3: Survives App Close & Laptop Shutdown) ──

_APPLIED_STATE_FILENAME = "applied_state.json"


def load_applied_frame_mask_state(state_dir: Path) -> dict[str, Any]:
    """Load persisted Frame & Mask applied state from disk."""
    import json

    state_file = state_dir / _APPLIED_STATE_FILENAME
    if not state_file.is_file():
        return {"version": 1, "timelines": {}}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("timelines"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "timelines": {}}


def _write_applied_frame_mask_state(state_dir: Path, data: dict[str, Any]) -> Path:
    """Atomically write applied_state.json to disk."""
    import json

    state_dir.mkdir(parents=True, exist_ok=True)
    state_file = state_dir / _APPLIED_STATE_FILENAME
    tmp_file = state_dir / f"{_APPLIED_STATE_FILENAME}.tmp"
    tmp_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp_file.replace(state_file)
    return state_file


def save_applied_frame_mask_records(
    state_dir: Path,
    timeline_name: str,
    track_index: int,
    records: list[dict[str, Any]],
) -> Path:
    """Upsert applied Frame & Mask clip records (with .comp backup paths) into persistent vault."""
    import time

    tl_key = (timeline_name or "default").strip() or "default"
    tr_key = str(int(track_index))
    state = load_applied_frame_mask_state(state_dir)
    timelines = state.setdefault("timelines", {})
    tl_bucket = timelines.setdefault(tl_key, {"tracks": {}})
    tracks = tl_bucket.setdefault("tracks", {})
    existing: list[dict[str, Any]] = list(tracks.get(tr_key) or [])

    now = round(time.time(), 3)
    for rec in records:
        c_idx = int(rec.get("clip_index", -1))
        name = str(rec.get("name") or "")
        tl_s = round(float(rec.get("tl_start") or 0.0), 3)
        tl_e = round(float(rec.get("tl_end") or 0.0), 3)
        entry = {
            "clip_index": c_idx,
            "name": name,
            "tl_start": tl_s,
            "tl_end": tl_e,
            "comp_path": str(rec.get("comp_path") or ""),
            "fusion_cfg": rec.get("fusion_cfg") or {},
            "updated_at": now,
        }
        replaced = False
        for i, prev in enumerate(existing):
            same_idx = int(prev.get("clip_index", -999)) == c_idx and c_idx >= 0
            same_span = (
                abs(float(prev.get("tl_start") or 0.0) - tl_s) < 0.05
                and abs(float(prev.get("tl_end") or 0.0) - tl_e) < 0.05
                and str(prev.get("name") or "") == name
            )
            if same_idx or same_span:
                old_comp = str(prev.get("comp_path") or "")
                if old_comp and old_comp != entry["comp_path"]:
                    try:
                        Path(old_comp).unlink(missing_ok=True)
                    except OSError:
                        pass
                existing[i] = entry
                replaced = True
                break
        if not replaced:
            existing.append(entry)

    tracks[tr_key] = existing
    return _write_applied_frame_mask_state(state_dir, state)


def remove_applied_frame_mask_records(
    state_dir: Path,
    timeline_name: str,
    track_index: int,
    clip_indices: list[int] | None = None,
    remove_all_on_track: bool = False,
) -> int:
    """Remove persisted Frame & Mask clip records and delete their .comp backups on explicit Remove/Undo."""
    tl_key = (timeline_name or "default").strip() or "default"
    tr_key = str(int(track_index))
    state = load_applied_frame_mask_state(state_dir)
    tl_bucket = (state.get("timelines") or {}).get(tl_key)
    if not isinstance(tl_bucket, dict):
        return 0
    tracks = tl_bucket.get("tracks")
    if not isinstance(tracks, dict) or tr_key not in tracks:
        return 0

    existing: list[dict[str, Any]] = list(tracks.get(tr_key) or [])
    if not existing:
        return 0

    idx_set = {int(i) for i in (clip_indices or [])}
    kept: list[dict[str, Any]] = []
    removed = 0
    for rec in existing:
        c_idx = int(rec.get("clip_index", -1))
        should_remove = remove_all_on_track or (bool(idx_set) and c_idx in idx_set)
        if should_remove:
            removed += 1
            comp_path = str(rec.get("comp_path") or "")
            if comp_path:
                try:
                    Path(comp_path).unlink(missing_ok=True)
                except OSError:
                    pass
        else:
            kept.append(rec)

    tracks[tr_key] = kept
    _write_applied_frame_mask_state(state_dir, state)
    return removed


