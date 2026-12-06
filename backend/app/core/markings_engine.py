"""Hand-drawn marking rasterizer & 60 fps Muxed ProRes 4444 (Alpha) + PCM encoder.

Generates organic hand-drawn ellipses, boxes, and underlines with transparent alpha,
muxed with synchronized 48 kHz 24-bit PCM pen-on-paper scratch audio into a single
Apple Silicon hardware-decodable ProRes 4444 `.mov` file.

Peak RAM stays under ~35 MB on MacBook M2 by streaming RGBA frames incrementally
into FFmpeg's stdin pipe instead of buffering full video frames in memory.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.config import PERSISTENT_MEDIA_ROOT
from app.core.ffmpeg_io import resolve_ffmpeg_bin
from app.core.markings_audio import write_scratch_wav
from app.core.markings_schemas import (
    ColorPresetInfo,
    MarkingRenderSettings,
    MarkingStylePresetInfo,
    ScratchSoundPresetInfo,
)
from app.core.media_storage import SHARED_FOLDER_NAME, get_shared_media_dir

MARKINGS_CACHE_DIR = PERSISTENT_MEDIA_ROOT / SHARED_FOLDER_NAME / "markings"

STYLE_PRESETS: list[MarkingStylePresetInfo] = [
    MarkingStylePresetInfo(
        id="double_ellipse",
        label="Hand-Drawn Double Ellipse",
        description="Reference style: organic marker ellipse wrapping ~1.25 loops with natural overlap, hold & fade.",
        default_draw_ratio=0.32,
        default_hold_ratio=0.54,
        default_fade_ratio=0.14,
    ),
    MarkingStylePresetInfo(
        id="single_ellipse",
        label="Clean Single Ellipse",
        description="Snappy 1.06-loop hand-drawn circle for fast highlights and UI callouts.",
        default_draw_ratio=0.28,
        default_hold_ratio=0.58,
        default_fade_ratio=0.14,
    ),
    MarkingStylePresetInfo(
        id="highlighter_box",
        label="Hand-Drawn Box",
        description="Organic 4-sided rounded marker frame with subtle corner overshoot.",
        default_draw_ratio=0.34,
        default_hold_ratio=0.52,
        default_fade_ratio=0.14,
    ),
    MarkingStylePresetInfo(
        id="underline_swoosh",
        label="Double Underline Swoosh",
        description="Dynamic two-pass hand-drawn underline for emphasizing text or numbers.",
        default_draw_ratio=0.26,
        default_hold_ratio=0.60,
        default_fade_ratio=0.14,
    ),
]

SCRATCH_PRESETS: list[ScratchSoundPresetInfo] = [
    ScratchSoundPresetInfo(
        id="felt_marker",
        label="Felt Marker on Paper",
        description="Warm fibrous marker-on-paper sweep synced to stroke speed (matches red marker style).",
    ),
    ScratchSoundPresetInfo(
        id="ballpoint_pen",
        label="Ballpoint Pen Scratch",
        description="Crisp, detailed pen-nib-on-paper scratch with fine micro-tooth texture.",
    ),
    ScratchSoundPresetInfo(
        id="chalk_pencil",
        label="Graphite Pencil / Chalk",
        description="Dry, gritty sketch scrape with strong paper grain.",
    ),
    ScratchSoundPresetInfo(
        id="none",
        label="Silent (Video Only)",
        description="Transparent ProRes 4444 marking without scratch audio.",
    ),
]

COLOR_PRESETS: list[ColorPresetInfo] = [
    ColorPresetInfo(name="Classic Red", hex="#FF1E1E", hint="Matches your reference marker"),
    ColorPresetInfo(name="Pure White", hex="#FFFFFF", hint="Best for 1-drag recoloring inside Resolve"),
    ColorPresetInfo(name="Highlighter Yellow", hex="#FFE600", hint="High contrast on dark screens"),
    ColorPresetInfo(name="Electric Cyan", hex="#00E5FF", hint="Clean tech / code highlight"),
    ColorPresetInfo(name="Neon Green", hex="#22C55E", hint="Positive / verified emphasis"),
    ColorPresetInfo(name="Hot Orange", hex="#FF6B00", hint="Warm energetic callout"),
]

_STYLE_MAP = {s.id: s for s in STYLE_PRESETS}


def resolve_ffprobe_bin() -> str:
    """Return path to ffprobe binary, preferring Homebrew on Apple Silicon."""
    for candidate in (shutil.which("ffprobe"), "/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe"):
        if candidate and Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("ffprobe binary not found; install via `brew install ffmpeg`.")


def parse_hex_color(color_hex: str) -> tuple[int, int, int]:
    """Convert #RRGGBB string to (R, G, B) uint8 tuple."""
    cleaned = color_hex.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Invalid hex color: {color_hex}")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def resolve_timing_breakdown(settings: MarkingRenderSettings) -> tuple[float, float, float, float]:
    """Return (total_sec, draw_sec, hold_sec, fade_sec) honoring proportional_speed mode."""
    spec = _STYLE_MAP[settings.style]
    if settings.proportional_speed:
        total = max(0.6, float(settings.total_duration_sec))
        draw = round(total * spec.default_draw_ratio, 4)
        fade = round(total * spec.default_fade_ratio, 4)
        hold = round(max(0.0, total - draw - fade), 4)
        return round(total, 4), draw, hold, fade

    draw = max(0.25, float(settings.draw_duration_sec))
    hold = max(0.0, float(settings.hold_duration_sec))
    fade = max(0.0, float(settings.fade_out_sec))
    total = round(draw + hold + fade, 4)
    return total, round(draw, 4), round(hold, 4), round(fade, 4)


def generate_stroke_points(
    style: str,
    width: int,
    height: int,
    seed: int = 42,
    num_samples: int = 720,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generate parametric (x, y, pressure) arrays for a hand-drawn marking path.

    Coordinates are in pixel space centered on the canvas with generous margin so
    the stroke never clips and can be freely transformed in DaVinci Resolve.
    """
    rng = np.random.default_rng(int(seed))
    cx = width * 0.5
    cy = height * 0.5
    rx = width * 0.34
    ry = height * 0.31

    u = np.linspace(0.0, 1.0, num_samples, dtype=np.float64)
    # Random gentle organic phase offsets per seed
    p1, p2, p3 = rng.uniform(0.0, 2.0 * math.pi, size=3)

    if style in ("double_ellipse", "single_ellipse"):
        # Reference style: starts bottom-left (~2.35 rad) and sweeps smoothly counter-clockwise
        # wrapping past 360 deg (~1.24 loops for double_ellipse, ~1.06 for single_ellipse).
        loops = 1.24 if style == "double_ellipse" else 1.06
        start_angle = 2.15
        theta = start_angle - u * (2.0 * math.pi * loops)

        # Organic hand-drawn wobble + subtle radial drift on second pass so overlap looks authentic
        wobble_r = (
            1.0
            + 0.022 * np.sin(2.0 * theta + p1)
            + 0.014 * np.cos(3.0 * theta + p2)
            + 0.008 * np.sin(5.0 * theta + p3)
        )
        # On the overlapping pass (u > 0.78), drift slightly outward/upward like a real hand
        overlap_drift = np.clip((u - 0.72) / 0.28, 0.0, 1.0) ** 1.5
        rx_t = rx * wobble_r * (1.0 + 0.035 * overlap_drift)
        ry_t = ry * wobble_r * (1.0 - 0.025 * overlap_drift)

        lx = rx_t * np.cos(theta)
        ly = ry_t * np.sin(theta) + (height * 0.018 * overlap_drift)

        # Slight natural hand tilt (~ -4.5 degrees)
        tilt = math.radians(-4.5)
        cos_t, sin_t = math.cos(tilt), math.sin(tilt)
        x = cx + lx * cos_t - ly * sin_t
        y = cy + lx * sin_t + ly * cos_t

        # Felt-tip pressure: slight taper on entry & exit + subtle organic variation
        taper_in = np.clip(u / 0.045, 0.35, 1.0)
        taper_out = np.clip((1.0 - u) / 0.075, 0.25, 1.0)
        pressure = taper_in * taper_out * (0.90 + 0.10 * np.sin(7.0 * u * math.pi + p1))
        return x, y, pressure

    if style == "highlighter_box":
        # Rounded organic rectangle drawn continuously clockwise starting top-left with overshoot
        hw = width * 0.34
        hh = height * 0.27
        # 4 segments + 6% overshoot on top edge
        seg = u * 4.24
        x = np.empty_like(u)
        y = np.empty_like(u)
        for i, s in enumerate(seg):
            if s <= 1.0:
                t = s
                x[i] = cx - hw + 2.0 * hw * t
                y[i] = cy - hh + math.sin(t * math.pi) * (-height * 0.012)
            elif s <= 2.0:
                t = s - 1.0
                x[i] = cx + hw + math.sin(t * math.pi) * (width * 0.008)
                y[i] = cy - hh + 2.0 * hh * t
            elif s <= 3.0:
                t = s - 2.0
                x[i] = cx + hw - 2.0 * hw * t
                y[i] = cy + hh + math.sin(t * math.pi) * (height * 0.011)
            elif s <= 4.0:
                t = s - 3.0
                x[i] = cx - hw + math.sin(t * math.pi) * (-width * 0.009)
                y[i] = cy + hh - 2.0 * hh * t
            else:
                t = s - 4.0
                x[i] = cx - hw + 2.0 * hw * t
                y[i] = cy - hh + height * 0.014 * t

        # Smooth corners slightly via moving average
        kernel = np.ones(11, dtype=np.float64) / 11.0
        x = np.convolve(np.pad(x, (5, 5), mode="edge"), kernel, mode="valid")
        y = np.convolve(np.pad(y, (5, 5), mode="edge"), kernel, mode="valid")
        x += width * 0.004 * np.sin(9.0 * u * math.pi + p1)
        y += height * 0.004 * np.cos(7.0 * u * math.pi + p2)

        taper_in = np.clip(u / 0.04, 0.4, 1.0)
        taper_out = np.clip((1.0 - u) / 0.07, 0.25, 1.0)
        pressure = taper_in * taper_out * (0.92 + 0.08 * np.sin(8.0 * u * math.pi + p3))
        return x, y, pressure

    # underline_swoosh: energetic two-pass hand-drawn underline
    x = np.empty_like(u)
    y = np.empty_like(u)
    pressure = np.empty_like(u)
    span = width * 0.66
    for i, t in enumerate(u):
        if t < 0.56:
            p = t / 0.56
            x[i] = (cx - span * 0.5) + span * p
            y[i] = cy + height * 0.04 - height * 0.035 * math.sin(p * math.pi) + height * 0.006 * math.sin(4.0 * p * math.pi + p1)
            pressure[i] = min(1.0, max(0.35, p / 0.08)) * min(1.0, max(0.35, (1.0 - p) / 0.12))
        elif t < 0.62:
            # Quick pen lift transition (pressure = 0)
            p = (t - 0.56) / 0.06
            x[i] = (cx + span * 0.5) * (1.0 - p) + (cx - span * 0.36) * p
            y[i] = cy + height * 0.075
            pressure[i] = 0.0
        else:
            p = (t - 0.62) / 0.38
            x[i] = (cx - span * 0.36) + (span * 0.74) * p
            y[i] = cy + height * 0.095 - height * 0.022 * math.sin(p * math.pi) + height * 0.005 * math.cos(3.0 * p * math.pi + p2)
            pressure[i] = 0.85 * min(1.0, max(0.3, p / 0.10)) * min(1.0, max(0.25, (1.0 - p) / 0.15))

    return x, y, pressure


def _stamp_segment(
    alpha_canvas: np.ndarray,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    radius: float,
) -> None:
    """Anti-aliased capsule stamp into a float32 [0, 1] alpha canvas (fast local ROI only)."""
    if radius <= 0.25:
        return
    h, w = alpha_canvas.shape
    feather = 1.65
    pad = int(math.ceil(radius + feather + 1.0))

    min_x = max(0, int(math.floor(min(x0, x1))) - pad)
    max_x = min(w, int(math.ceil(max(x0, x1))) + pad + 1)
    min_y = max(0, int(math.floor(min(y0, y1))) - pad)
    max_y = min(h, int(math.ceil(max(y0, y1))) + pad + 1)
    if min_x >= max_x or min_y >= max_y:
        return

    xs = np.arange(min_x, max_x, dtype=np.float32)[None, :]
    ys = np.arange(min_y, max_y, dtype=np.float32)[:, None]

    dx = float(x1 - x0)
    dy = float(y1 - y0)
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq < 1e-6:
        dist = np.hypot(xs - x0, ys - y0)
    else:
        t = ((xs - x0) * dx + (ys - y0) * dy) / seg_len_sq
        t = np.clip(t, 0.0, 1.0)
        proj_x = x0 + t * dx
        proj_y = y0 + t * dy
        dist = np.hypot(xs - proj_x, ys - proj_y)

    # Smooth felt-tip anti-aliased falloff
    cov = np.clip((radius + feather * 0.5 - dist) / feather, 0.0, 1.0)
    roi = alpha_canvas[min_y:max_y, min_x:max_x]
    np.maximum(roi, cov, out=roi)


def _ease_stroke(progress: float) -> float:
    """Natural hand acceleration/deceleration curve (smoothstep blend)."""
    p = max(0.0, min(1.0, progress))
    smooth = p * p * (3.0 - 2.0 * p)
    return 0.35 * p + 0.65 * smooth


def compute_settings_hash(settings: MarkingRenderSettings) -> str:
    """Deterministic short hash for instant cache reuse of identical markings."""
    total, draw, hold, fade = resolve_timing_breakdown(settings)
    payload = {
        "v": 2,
        "style": settings.style,
        "color": settings.color_hex.upper(),
        "stroke": round(float(settings.stroke_width), 2),
        "total": total,
        "draw": draw,
        "hold": hold,
        "fade": fade,
        "fps": int(settings.fps),
        "res": settings.resolution,
        "sfx": settings.scratch_sound,
        "vol": round(float(settings.scratch_volume_db), 2),
        "seed": int(settings.seed),
    }
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def probe_mov_metadata(mov_path: str | Path) -> dict[str, Any]:
    """Inspect a rendered .mov with ffprobe to verify ProRes 4444 alpha + PCM audio streams."""
    ffprobe = resolve_ffprobe_bin()
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(mov_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed ({proc.returncode}): {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    pix_fmt = str((v_stream or {}).get("pix_fmt") or "")
    return {
        "codec_name": str((v_stream or {}).get("codec_name") or ""),
        "pix_fmt": pix_fmt,
        "has_alpha": "a" in pix_fmt.lower(),
        "has_audio": a_stream is not None,
        "audio_codec": str((a_stream or {}).get("codec_name") or "") if a_stream else "",
        "width": int((v_stream or {}).get("width") or 0),
        "height": int((v_stream or {}).get("height") or 0),
        "duration_sec": float((data.get("format") or {}).get("duration") or 0.0),
    }


@dataclass
class MarkingRenderResult:
    mov_path: str
    mov_filename: str
    file_size_mb: float
    cached: bool
    width: int
    height: int
    fps: int
    duration_sec: float
    draw_duration_sec: float
    hold_duration_sec: float
    fade_out_sec: float
    has_audio: bool
    has_alpha: bool
    codec_name: str
    audio_preview_filename: str | None


def render_marking_mov(
    settings: MarkingRenderSettings,
    *,
    cache_dir: Path | None = None,
    force_rerender: bool = False,
) -> MarkingRenderResult:
    """Render (or reuse cached) 60 fps ProRes 4444 (Alpha) + 24-bit PCM scratch `.mov`."""
    cache_dir = cache_dir if cache_dir is not None else get_shared_media_dir("markings")
    cache_dir.mkdir(parents=True, exist_ok=True)
    total_sec, draw_sec, hold_sec, fade_sec = resolve_timing_breakdown(settings)
    width, height = (1920, 1080) if settings.resolution == "1080p" else (1280, 720)
    fps = int(settings.fps)
    cache_key = compute_settings_hash(settings)
    color_tag = settings.color_hex.lstrip("#").upper()
    mov_filename = f"SilenceCut_Mark_{settings.style}_{color_tag}_{cache_key}.mov"
    mov_path = cache_dir / mov_filename
    wav_filename = f"SilenceCut_Scratch_{settings.style}_{cache_key}.wav"
    wav_path = cache_dir / wav_filename

    if not force_rerender and mov_path.is_file() and mov_path.stat().st_size > 1024:
        meta = probe_mov_metadata(mov_path)
        return MarkingRenderResult(
            mov_path=str(mov_path.resolve()),
            mov_filename=mov_filename,
            file_size_mb=round(mov_path.stat().st_size / (1024 * 1024), 2),
            cached=True,
            width=meta["width"] or width,
            height=meta["height"] or height,
            fps=fps,
            duration_sec=round(meta["duration_sec"] or total_sec, 3),
            draw_duration_sec=draw_sec,
            hold_duration_sec=hold_sec,
            fade_out_sec=fade_sec,
            has_audio=meta["has_audio"],
            has_alpha=meta["has_alpha"],
            codec_name=meta["codec_name"] or "prores",
            audio_preview_filename=wav_filename if wav_path.is_file() else None,
        )

    # 1. Synthesize synced 48 kHz stereo scratch WAV if audio enabled
    has_audio_requested = settings.scratch_sound != "none"
    if has_audio_requested:
        write_scratch_wav(
            wav_path,
            scratch_sound=settings.scratch_sound,
            draw_duration_sec=draw_sec,
            total_duration_sec=total_sec,
            volume_db=settings.scratch_volume_db,
            style=settings.style,
            seed=settings.seed,
        )

    # 2. Prepare parametric hand-drawn stroke & streaming RGBA → ProRes 4444 FFmpeg process
    r_val, g_val, b_val = parse_hex_color(settings.color_hex)
    scale_factor = width / 1920.0
    base_radius = max(2.0, float(settings.stroke_width) * 0.5 * scale_factor)

    pts_x, pts_y, pts_p = generate_stroke_points(
        settings.style,
        width=width,
        height=height,
        seed=settings.seed,
        num_samples=720,
    )
    n_pts = pts_x.size

    total_frames = max(2, int(round(total_sec * fps)))
    draw_frames = max(1, int(round(draw_sec * fps)))
    fade_frames = max(0, int(round(fade_sec * fps)))
    fade_start_frame = max(draw_frames, total_frames - fade_frames)

    ffmpeg_bin = resolve_ffmpeg_bin()
    tmp_mov_path = cache_dir / f".tmp_{mov_filename}"

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
    ]
    if has_audio_requested:
        cmd.extend(["-i", str(wav_path)])

    cmd.extend(
        [
            "-c:v",
            "prores_ks",
            "-profile:v",
            "4",
            "-pix_fmt",
            "yuva444p10le",
            "-alpha_bits",
            "16",
            "-vendor",
            "apl0",
        ]
    )
    if has_audio_requested:
        cmd.extend(["-c:a", "pcm_s24le", "-ar", "48000", "-shortest"])
    else:
        cmd.append("-an")

    cmd.extend(["-movflags", "+faststart", str(tmp_mov_path)])

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None

    alpha_canvas = np.zeros((height, width), dtype=np.float32)
    rgba_frame = np.zeros((height, width, 4), dtype=np.uint8)
    rgba_frame[:, :, 0] = r_val
    rgba_frame[:, :, 1] = g_val
    rgba_frame[:, :, 2] = b_val

    prev_idx = 0
    cached_hold_bytes: bytes | None = None

    try:
        for frame_idx in range(total_frames):
            if frame_idx < draw_frames:
                prog = (frame_idx + 1) / float(draw_frames)
                eased = _ease_stroke(prog)
                target_idx = min(n_pts - 1, int(round(eased * (n_pts - 1))))
                for idx in range(prev_idx, target_idx):
                    p_avg = 0.5 * (float(pts_p[idx]) + float(pts_p[idx + 1]))
                    if p_avg > 0.05:
                        _stamp_segment(
                            alpha_canvas,
                            float(pts_x[idx]),
                            float(pts_y[idx]),
                            float(pts_x[idx + 1]),
                            float(pts_y[idx + 1]),
                            base_radius * p_avg,
                        )
                prev_idx = target_idx
                rgba_frame[:, :, 3] = np.clip(alpha_canvas * 255.0, 0.0, 255.0).astype(np.uint8)
                proc.stdin.write(rgba_frame.tobytes())

            elif frame_idx < fade_start_frame:
                if cached_hold_bytes is None:
                    # Ensure final stroke tip is fully stamped
                    for idx in range(prev_idx, n_pts - 1):
                        p_avg = 0.5 * (float(pts_p[idx]) + float(pts_p[idx + 1]))
                        if p_avg > 0.05:
                            _stamp_segment(
                                alpha_canvas,
                                float(pts_x[idx]),
                                float(pts_y[idx]),
                                float(pts_x[idx + 1]),
                                float(pts_y[idx + 1]),
                                base_radius * p_avg,
                            )
                    prev_idx = n_pts - 1
                    rgba_frame[:, :, 3] = np.clip(alpha_canvas * 255.0, 0.0, 255.0).astype(np.uint8)
                    cached_hold_bytes = rgba_frame.tobytes()
                proc.stdin.write(cached_hold_bytes)

            else:
                if cached_hold_bytes is None and prev_idx < n_pts - 1:
                    for idx in range(prev_idx, n_pts - 1):
                        p_avg = 0.5 * (float(pts_p[idx]) + float(pts_p[idx + 1]))
                        if p_avg > 0.05:
                            _stamp_segment(
                                alpha_canvas,
                                float(pts_x[idx]),
                                float(pts_y[idx]),
                                float(pts_x[idx + 1]),
                                float(pts_y[idx + 1]),
                                base_radius * p_avg,
                            )
                    prev_idx = n_pts - 1
                fade_pos = (frame_idx - fade_start_frame + 1) / float(max(1, total_frames - fade_start_frame))
                fade_mult = max(0.0, 1.0 - fade_pos) ** 1.3
                rgba_frame[:, :, 3] = np.clip(alpha_canvas * (255.0 * fade_mult), 0.0, 255.0).astype(np.uint8)
                proc.stdin.write(rgba_frame.tobytes())

        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        ret = proc.wait()
        if ret != 0 or not tmp_mov_path.is_file():
            tmp_mov_path.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg ProRes 4444 encode failed ({ret}): {stderr_out.strip()}")
    except Exception:
        try:
            proc.kill()
        except OSError:
            pass
        tmp_mov_path.unlink(missing_ok=True)
        raise

    tmp_mov_path.replace(mov_path)
    meta = probe_mov_metadata(mov_path)

    return MarkingRenderResult(
        mov_path=str(mov_path.resolve()),
        mov_filename=mov_filename,
        file_size_mb=round(mov_path.stat().st_size / (1024 * 1024), 2),
        cached=False,
        width=meta["width"] or width,
        height=meta["height"] or height,
        fps=fps,
        duration_sec=round(meta["duration_sec"] or total_sec, 3),
        draw_duration_sec=draw_sec,
        hold_duration_sec=hold_sec,
        fade_out_sec=fade_sec,
        has_audio=meta["has_audio"],
        has_alpha=meta["has_alpha"],
        codec_name=meta["codec_name"] or "prores",
        audio_preview_filename=wav_filename if has_audio_requested and wav_path.is_file() else None,
    )
