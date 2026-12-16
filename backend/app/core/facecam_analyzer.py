"""Adaptive lighting telemetry analyzer and skin-safe ASC-CDL solver for Facecam Pro."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Sequence

import numpy as np

from app.core.facecam_schemas import (
    ComputedCdl,
    FacecamCropRegion,
    FacecamMode,
    FacecamOverrides,
    FacecamPresetId,
    FacecamPresetInfo,
    LightingClass,
    LightingTelemetry,
)

NOISE_FLOOR_FFMPEG_THRESHOLD = 0.018

FACECAM_PRESETS: list[FacecamPresetInfo] = [
    FacecamPresetInfo(
        preset_id="crisp_studio",
        name="Crisp Studio",
        tagline="DSLR clarity · Balanced skin tones",
        description="Neutralizes indoor color cast, adds micro-contrast and optical sharpening with a gentle studio vignette.",
        default_sharpness=0.50,
        default_contrast=1.09,
        default_saturation=1.06,
        default_warmth=0.02,
        default_vignette=0.22,
        default_denoise=0.30,
        drx_filename="facecam_crisp_studio.drx",
    ),
    FacecamPresetInfo(
        preset_id="warm_broadcast",
        name="Warm Broadcast",
        tagline="Rich YouTube creator look",
        description="Slightly warmer midtones with smooth highlight roll-off and punchy subject separation.",
        default_sharpness=0.45,
        default_contrast=1.11,
        default_saturation=1.09,
        default_warmth=0.07,
        default_vignette=0.28,
        default_denoise=0.32,
        drx_filename="facecam_warm_broadcast.drx",
    ),
    FacecamPresetInfo(
        preset_id="clean_daylight",
        name="Clean Daylight",
        tagline="Natural window-lit look",
        description="Controls bright highlights, preserves crisp whites, and keeps sharpening natural without over-processing.",
        default_sharpness=0.38,
        default_contrast=1.05,
        default_saturation=1.03,
        default_warmth=-0.01,
        default_vignette=0.14,
        default_denoise=0.20,
        drx_filename="facecam_clean_daylight.drx",
    ),
    FacecamPresetInfo(
        preset_id="lowlight_rescue",
        name="Low-Light Rescue",
        tagline="Evening grain cleanup + lift",
        description="Lifts dim shadows cleanly, applies 3D denoising before edge sharpening so night shoots stay clean.",
        default_sharpness=0.36,
        default_contrast=1.06,
        default_saturation=1.05,
        default_warmth=0.03,
        default_vignette=0.18,
        default_denoise=0.62,
        drx_filename="facecam_lowlight_rescue.drx",
    ),
]

PRESET_MAP: dict[FacecamPresetId, FacecamPresetInfo] = {p.preset_id: p for p in FACECAM_PRESETS}


def _clamp(val: float, lo: float, hi: float) -> float:
    return float(max(lo, min(hi, val)))


def _laplacian_variance(luma: np.ndarray) -> float:
    """Fast 3x3 discrete Laplacian variance (blur/sharpness proxy)."""
    if luma.shape[0] < 3 or luma.shape[1] < 3:
        return 0.0
    lap = (
        -4.0 * luma[1:-1, 1:-1]
        + luma[:-2, 1:-1]
        + luma[2:, 1:-1]
        + luma[1:-1, :-2]
        + luma[1:-1, 2:]
    )
    return float(np.var(lap))


def _estimate_noise_floor(luma: np.ndarray) -> float:
    """Estimate sensor grain via MAD of high-pass residual in the flattest 30% of 8x8 blocks."""
    h, w = luma.shape
    if h < 16 or w < 16:
        return 0.0
    # 3x3 box-filter residual
    blur = (
        luma[:-2, :-2] + luma[:-2, 1:-1] + luma[:-2, 2:]
        + luma[1:-1, :-2] + luma[1:-1, 1:-1] + luma[1:-1, 2:]
        + luma[2:, :-2] + luma[2:, 1:-1] + luma[2:, 2:]
    ) / 9.0
    resid = np.abs(luma[1:-1, 1:-1] - blur)

    bh = (resid.shape[0] // 8) * 8
    bw = (resid.shape[1] // 8) * 8
    if bh < 8 or bw < 8:
        return float(1.4826 * np.median(resid))

    blocks = resid[:bh, :bw].reshape(bh // 8, 8, bw // 8, 8).transpose(0, 2, 1, 3)
    block_stds = blocks.std(axis=(2, 3)).ravel()
    k = max(1, int(len(block_stds) * 0.30))
    flat_idx = np.argpartition(block_stds, k - 1)[:k]
    flat_blocks = blocks.reshape(-1, 64)[flat_idx]
    mad = float(np.median(flat_blocks))
    return float(1.4826 * mad)


def crop_rgb_frames(
    frames: Sequence[np.ndarray],
    crop_region: FacecamCropRegion | None,
) -> list[np.ndarray]:
    """Slice float32 RGB frames to the normalized FacecamCropRegion (non-destructive analysis ROI)."""
    if not frames:
        return []
    if crop_region is None or crop_region.is_full_frame():
        return list(frames)
    c = crop_region.clamped()
    cropped: list[np.ndarray] = []
    for frame in frames:
        arr = np.asarray(frame, dtype=np.float32)
        h, w = arr.shape[0], arr.shape[1]
        x0 = max(0, min(w - 16, int(round(c.x * w))))
        y0 = max(0, min(h - 16, int(round(c.y * h))))
        x1 = max(x0 + 16, min(w, int(round((c.x + c.w) * w))))
        y1 = max(y0 + 16, min(h, int(round((c.y + c.h) * h))))
        cropped.append(arr[y0:y1, x0:x1, :3])
    return cropped


def detect_non_black_subject_box(
    frames: Sequence[np.ndarray],
    luma_threshold: float = 0.035,
) -> FacecamCropRegion | None:
    """Detect bounding box of a Frame & Mask / PiP facecam sitting on a black/transparent background."""
    if not frames:
        return None
    union_mask: np.ndarray | None = None
    h, w = 0, 0
    for frame in frames:
        arr = np.asarray(frame, dtype=np.float32)
        if arr.ndim != 3 or arr.shape[2] < 3:
            continue
        if arr.max() > 1.5:
            arr = arr / 255.0
        rgb = np.clip(arr[..., :3], 0.0, 1.0)
        luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
        m = luma > luma_threshold
        if union_mask is None:
            union_mask = m
            h, w = luma.shape
        elif luma.shape == union_mask.shape:
            union_mask = union_mask | m
    if union_mask is None or h < 16 or w < 16:
        return None
    active_ratio = float(np.count_nonzero(union_mask)) / float(h * w)
    # Only treat as a masked/PiP region if non-black pixels are clearly a bounded sub-region
    if active_ratio < 0.015 or active_ratio > 0.88:
        return None
    ys, xs = np.where(union_mask)
    if ys.size < 32 or xs.size < 32:
        return None
    # Use 1st/99th percentiles to ignore stray 1-pixel shadow noise
    y0 = max(0, int(np.percentile(ys, 1)) - max(2, int(h * 0.01)))
    y1 = min(h, int(np.percentile(ys, 99)) + max(2, int(h * 0.01)))
    x0 = max(0, int(np.percentile(xs, 1)) - max(2, int(w * 0.01)))
    x1 = min(w, int(np.percentile(xs, 99)) + max(2, int(w * 0.01)))
    box = FacecamCropRegion(
        x=x0 / float(w),
        y=y0 / float(h),
        w=(x1 - x0) / float(w),
        h=(y1 - y0) / float(h),
    ).clamped()
    if box.is_full_frame():
        return None
    return box


def load_still_frames_rgb(
    image_paths: Sequence[Path],
    target_width: int = 480,
) -> list[np.ndarray]:
    """Load Resolve-exported PNG/JPEG stills into float32 [0, 1] RGB arrays via FFmpeg."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found in PATH.")
    ffprobe_bin = shutil.which("ffprobe")

    frames: list[np.ndarray] = []
    for p in image_paths:
        if not p.is_file():
            continue
        w_out = target_width
        h_out = max(64, int(round(target_width * 9 / 16)) // 2 * 2)
        if ffprobe_bin:
            probe = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=width,height",
                    "-of",
                    "csv=p=0:s=x",
                    str(p),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            raw_dim = (probe.stdout or "").strip().splitlines()
            if raw_dim and "x" in raw_dim[0]:
                try:
                    src_w, src_h = [int(x) for x in raw_dim[0].split("x")[:2]]
                    if src_w > 0 and src_h > 0:
                        w_out = min(target_width, src_w)
                        w_out = max(32, w_out // 2 * 2)
                        h_out = max(32, int(round((src_h / src_w) * w_out)) // 2 * 2)
                except ValueError:
                    pass

        expected_bytes = w_out * h_out * 3
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(p),
                "-frames:v",
                "1",
                "-vf",
                f"scale={w_out}:{h_out}:flags=bilinear",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=12,
            check=False,
        )
        if proc.returncode == 0 and len(proc.stdout) >= expected_bytes:
            arr = np.frombuffer(proc.stdout[:expected_bytes], dtype=np.uint8).reshape((h_out, w_out, 3))
            frames.append(arr.astype(np.float32) / 255.0)
    if not frames:
        raise RuntimeError("Could not load any exported Resolve still frames for facecam analysis.")
    return frames


def analyze_rgb_frames(
    frames: Sequence[np.ndarray],
    ignore_black_border: bool = False,
) -> LightingTelemetry:
    """Analyze 1..N float32 RGB frames in [0, 1] and return optical lighting telemetry."""
    if not frames:
        raise ValueError("At least one RGB frame is required for facecam analysis.")

    luma_means: list[float] = []
    luma_p5s: list[float] = []
    luma_p95s: list[float] = []
    rg_shifts: list[float] = []
    bg_shifts: list[float] = []
    sharp_scores: list[float] = []
    noise_scores: list[float] = []
    skin_ratios: list[float] = []
    skin_lumas: list[float] = []
    skin_sats: list[float] = []
    skin_hues: list[float] = []

    for frame in frames:
        arr = np.asarray(frame, dtype=np.float32)
        if arr.ndim != 3 or arr.shape[2] < 3:
            raise ValueError("Each frame must have shape (H, W, 3).")
        if arr.max() > 1.5:
            arr = arr / 255.0
        rgb = np.clip(arr[..., :3], 0.0, 1.0)
        luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]

        # When analyzing a Frame & Mask circular/rounded Compound Clip, exclude pure-black surround
        valid_mask = np.ones_like(luma, dtype=bool)
        if ignore_black_border:
            non_black = luma > 0.025
            nb_ratio = float(np.count_nonzero(non_black)) / max(1, luma.size)
            if 0.03 <= nb_ratio <= 0.96:
                valid_mask = non_black

        valid_luma = luma[valid_mask]
        p5, p95 = np.percentile(valid_luma, [5, 95])
        luma_means.append(float(np.mean(valid_luma)))
        luma_p5s.append(float(p5))
        luma_p95s.append(float(p95))

        # Trimmed midtone mask for stable white-balance measurement
        mask = valid_mask & (luma >= max(0.05, p5)) & (luma <= min(0.95, p95))
        if np.count_nonzero(mask) < 32:
            mask = valid_mask
        r_m = float(np.mean(rgb[..., 0][mask])) + 1e-4
        g_m = float(np.mean(rgb[..., 1][mask])) + 1e-4
        b_m = float(np.mean(rgb[..., 2][mask])) + 1e-4
        rg_shifts.append((r_m - g_m) / g_m)
        bg_shifts.append((b_m - g_m) / g_m)

        # Skin-tone cluster telemetry (YCbCr + HSV skin heuristic for facecam protection)
        r_c, g_c, b_c = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        cb = 0.5 - 0.168736 * r_c - 0.331264 * g_c + 0.5 * b_c
        cr = 0.5 + 0.5 * r_c - 0.418688 * g_c - 0.081312 * b_c
        skin_mask = (
            valid_mask
            & (luma >= 0.14)
            & (luma <= 0.90)
            & (cb >= 0.30)
            & (cb <= 0.50)
            & (cr >= 0.52)
            & (cr <= 0.69)
            & (r_c > b_c + 0.03)
        )
        s_count = int(np.count_nonzero(skin_mask))
        s_ratio = s_count / max(1, int(np.count_nonzero(valid_mask)))
        skin_ratios.append(float(s_ratio))
        if s_count >= 24:
            sr = r_c[skin_mask]
            sg = g_c[skin_mask]
            sb = b_c[skin_mask]
            s_max = np.maximum(np.maximum(sr, sg), sb)
            s_min = np.minimum(np.minimum(sr, sg), sb)
            s_del = np.maximum(s_max - s_min, 1e-6)
            s_sat = np.where(s_max > 1e-6, (s_max - s_min) / np.maximum(s_max, 1e-6), 0.0)
            # Dominant R channel gives skin hue in degrees
            s_hue = np.mod(60.0 * ((sg - sb) / s_del), 360.0)
            skin_lumas.append(float(np.mean(luma[skin_mask])))
            skin_sats.append(float(np.mean(s_sat)))
            skin_hues.append(float(np.median(s_hue)))

        sharp_scores.append(_laplacian_variance(luma))
        noise_scores.append(_estimate_noise_floor(luma))

    luma_mean = float(np.mean(luma_means))
    luma_p5 = float(np.mean(luma_p5s))
    luma_p95 = float(np.mean(luma_p95s))
    span = float(max(0.0, luma_p95 - luma_p5))
    wb_rg = float(np.mean(rg_shifts))
    wb_bg = float(np.mean(bg_shifts))
    sharpness = float(np.mean(sharp_scores))
    noise_est = float(np.mean(noise_scores))
    skin_ratio = float(np.mean(skin_ratios)) if skin_ratios else 0.0
    skin_luma = float(np.mean(skin_lumas)) if skin_lumas else luma_mean
    skin_sat = float(np.mean(skin_sats)) if skin_sats else 0.30
    skin_hue = float(np.mean(skin_hues)) if skin_hues else 25.0

    # Classify room lighting & recommend Mode A vs Mode B
    if noise_est > NOISE_FLOOR_FFMPEG_THRESHOLD or (luma_mean < 0.28 and noise_est > 0.012):
        lighting_class: LightingClass = "low_light_noisy"
        recommended_mode: FacecamMode = "ffmpeg_lowlight"
        summary = (
            f"Dim/noisy lighting detected (luma {luma_mean:.2f}, noise {noise_est:.3f}). "
            "Recommended Mode B (VideoToolbox 3D Denoise + 3D LUT + CAS) to keep grain clean."
        )
    elif luma_mean > 0.68 or luma_p95 > 0.96:
        lighting_class = "overexposed_flat"
        recommended_mode = "resolve_color_page"
        summary = (
            f"Bright/overexposed lighting (luma {luma_mean:.2f}, p95 {luma_p95:.2f}). "
            "Pulling highlights back with filmic roll-off on Color Page 3D LUT."
        )
    elif wb_bg < -0.06 or wb_rg > 0.08:
        lighting_class = "warm_indoor"
        recommended_mode = "resolve_color_page"
        summary = (
            f"Warm indoor room cast detected (R/G {wb_rg:+.2f}, B/G {wb_bg:+.2f}). "
            "Neutralizing yellow cast with skin-tone-protected 3D LUT."
        )
    elif wb_bg > 0.07 or luma_mean < 0.38:
        lighting_class = "cool_dim"
        recommended_mode = "resolve_color_page"
        summary = (
            f"Cool/dim lighting detected (luma {luma_mean:.2f}, B/G {wb_bg:+.2f}). "
            "Lifting midtones and warming skin balance cleanly via 3D LUT."
        )
    else:
        lighting_class = "daylight_balanced"
        recommended_mode = "resolve_color_page"
        summary = (
            f"Balanced lighting (luma {luma_mean:.2f}, span {span:.2f}). "
            "Zero-load Native Color Page 3D LUT polish ready."
        )

    return LightingTelemetry(
        sample_count=len(frames),
        luma_mean=round(luma_mean, 4),
        luma_p5=round(luma_p5, 4),
        luma_p95=round(luma_p95, 4),
        dynamic_range_span=round(span, 4),
        wb_shift_rg=round(wb_rg, 4),
        wb_shift_bg=round(wb_bg, 4),
        sharpness_score=round(sharpness, 6),
        noise_floor_est=round(noise_est, 5),
        skin_pixel_ratio=round(_clamp(skin_ratio, 0.0, 1.0), 4),
        skin_luma_mean=round(_clamp(skin_luma, 0.0, 1.0), 4),
        skin_sat_mean=round(_clamp(skin_sat, 0.0, 1.0), 4),
        skin_hue_deg=round(_clamp(skin_hue, 0.0, 359.9), 2),
        lighting_class=lighting_class,
        recommended_mode=recommended_mode,
        summary=summary,
    )


def resolve_effective_mode(
    requested: FacecamMode | str,
    telemetry: LightingTelemetry,
) -> FacecamMode:
    if requested == "resolve_color_page":
        return "resolve_color_page"
    if requested == "ffmpeg_lowlight":
        return "ffmpeg_lowlight"
    return telemetry.recommended_mode


def compute_adaptive_cdl(
    telemetry: LightingTelemetry,
    overrides: FacecamOverrides,
) -> ComputedCdl:
    """Compute skin-tone-safe ASC-CDL values adapting to live lighting + preset + user bias."""
    preset = PRESET_MAP.get(overrides.preset_id, FACECAM_PRESETS[0])

    # 1. Exposure lift/pull toward comfortable facecam target luma (~0.48)
    slope_base = 1.0
    offset_base = 0.0
    power_base = 1.0

    if overrides.auto_lighting:
        target_luma = 0.48
        luma_err = target_luma - telemetry.luma_mean
        # Gentle slope + midtone gamma (power < 1 lifts midtones in ASC-CDL)
        slope_base = _clamp(1.0 + luma_err * 0.55, 0.86, 1.22)
        power_base = _clamp(1.0 - luma_err * 0.35, 0.84, 1.14)
        # Prevent highlight clipping if p95 is already high
        if telemetry.luma_p95 > 0.88 and slope_base > 1.0:
            slope_base = min(slope_base, 0.94 / max(telemetry.luma_p95, 0.5))
        # Subtle shadow floor anchor if footage is washed out (high p5)
        if telemetry.luma_p5 > 0.14:
            offset_base = _clamp(-(telemetry.luma_p5 - 0.10) * 0.25, -0.035, 0.0)
        elif telemetry.luma_p5 < 0.03 and telemetry.luma_mean < 0.36:
            offset_base = 0.012

    # 2. 50%-damped partial gray-world white balance (protects natural skin warmth)
    wb_r = 1.0
    wb_g = 1.0
    wb_b = 1.0
    if overrides.auto_lighting:
        wb_r = _clamp(1.0 - telemetry.wb_shift_rg * 0.42, 0.90, 1.10)
        wb_b = _clamp(1.0 - telemetry.wb_shift_bg * 0.48, 0.88, 1.14)
        # Normalize green anchor so overall luminance isn't shifted by WB
        wb_mean = (wb_r + wb_g + wb_b) / 3.0
        wb_r /= wb_mean
        wb_g /= wb_mean
        wb_b /= wb_mean

    # 3. Apply preset warmth + user exposure/warmth/contrast/saturation overrides
    total_warmth = _clamp(preset.default_warmth + overrides.warmth_bias, -0.25, 0.25)
    warm_r = 1.0 + total_warmth * 0.30
    warm_b = 1.0 - total_warmth * 0.30

    exp_mul = _clamp(1.0 + overrides.exposure_bias * 0.65, 0.78, 1.28)
    contrast_delta = overrides.contrast_boost - 1.0

    # Contrast via balanced slope/offset pivot around 0.45
    contrast_slope = _clamp(1.0 + contrast_delta * 0.45, 0.88, 1.18)
    contrast_offset = -contrast_delta * 0.045

    s_r = _clamp(slope_base * wb_r * warm_r * exp_mul * contrast_slope, 0.80, 1.28)
    s_g = _clamp(slope_base * wb_g * exp_mul * contrast_slope, 0.80, 1.28)
    s_b = _clamp(slope_base * wb_b * warm_b * exp_mul * contrast_slope, 0.80, 1.28)

    off = _clamp(offset_base + contrast_offset + overrides.exposure_bias * 0.04, -0.06, 0.06)
    pwr = _clamp(power_base - overrides.exposure_bias * 0.20, 0.80, 1.20)
    sat = _clamp(overrides.saturation_boost * (preset.default_saturation / 1.06), 0.75, 1.38)

    return ComputedCdl(
        node_index=1,
        slope=(round(s_r, 4), round(s_g, 4), round(s_b, 4)),
        offset=(round(off, 4), round(off, 4), round(off, 4)),
        power=(round(pwr, 4), round(pwr, 4), round(pwr, 4)),
        saturation=round(sat, 4),
    )


def sample_video_frames_rgb(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    num_samples: int = 5,
    target_width: int = 320,
) -> list[np.ndarray]:
    """Extract N evenly spaced lightweight RGB frames from [start_sec, end_sec] via FFmpeg."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found in PATH.")

    dur = max(0.2, end_sec - start_sec)
    count = max(1, min(8, num_samples))
    if count == 1:
        timestamps = [start_sec + dur * 0.5]
    else:
        timestamps = [start_sec + dur * (i + 0.5) / count for i in range(count)]

    # Probe native aspect ratio once via ffprobe (fast)
    ffprobe_bin = shutil.which("ffprobe")
    w_out = target_width
    h_out = 180
    if ffprobe_bin:
        probe = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=p=0:s=x",
                str(video_path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        raw_dim = (probe.stdout or "").strip().splitlines()
        if raw_dim and "x" in raw_dim[0]:
            try:
                src_w, src_h = [int(x) for x in raw_dim[0].split("x")[:2]]
                if src_w > 0 and src_h > 0:
                    h_out = max(64, int(round((src_h / src_w) * w_out)) // 2 * 2)
            except ValueError:
                pass

    expected_bytes = w_out * h_out * 3
    frames: list[np.ndarray] = []

    for ts in timestamps:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-nostdin",
                "-v",
                "error",
                "-ss",
                f"{max(0.0, ts):.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                f"scale={w_out}:{h_out}:flags=bilinear",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=12,
            check=False,
        )
        if proc.returncode == 0 and len(proc.stdout) >= expected_bytes:
            arr = np.frombuffer(proc.stdout[:expected_bytes], dtype=np.uint8).reshape((h_out, w_out, 3))
            frames.append(arr.astype(np.float32) / 255.0)

    if not frames:
        raise RuntimeError(f"Could not decode any sample frames from {video_path.name}.")
    return frames
