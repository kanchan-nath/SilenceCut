"""Facecam Pro FFmpeg preview & Mode B hardware VideoToolbox polish engine."""

from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

from app.config import REPO_ROOT
from app.core.facecam_analyzer import PRESET_MAP
from app.core.facecam_schemas import (
    ComputedCdl,
    FacecamCropRegion,
    FacecamOverrides,
    LightingTelemetry,
)

GRADES_DIR = REPO_ROOT / "resolve" / "grades"


def _clamp(val: float, lo: float, hi: float) -> float:
    return float(max(lo, min(hi, val)))


def resolve_drx_path(preset_id: str) -> Path | None:
    """Return bundled .drx PowerGrade path if present on disk."""
    preset = PRESET_MAP.get(preset_id)  # type: ignore[arg-type]
    if not preset:
        return None
    candidate = GRADES_DIR / preset.drx_filename
    return candidate if candidate.is_file() else None


def _escape_ffmpeg_filter_path(path: Path) -> str:
    s = str(path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    return s


def build_ffmpeg_facecam_filter_chain(
    telemetry: LightingTelemetry,
    cdl: ComputedCdl,
    overrides: FacecamOverrides,
    include_denoise: bool = True,
    lut_path: Path | None = None,
) -> str:
    """Build a lightweight, DSLR-style FFmpeg filter chain from telemetry + 3D LUT (or CDL) + sliders."""
    filters: list[str] = []

    # 1. 3D spatial+temporal denoise BEFORE color/sharpening (prevents evening grain amplification)
    if include_denoise and overrides.denoise > 0.02:
        # Scale gently with measured noise floor
        noise_boost = 1.25 if telemetry.noise_floor_est > 0.018 else 0.90
        d = _clamp(overrides.denoise * noise_boost, 0.0, 1.0)
        ls = round(0.8 + d * 3.2, 2)
        cs = round(1.2 + d * 4.2, 2)
        lt = round(1.5 + d * 4.5, 2)
        ct = round(2.0 + d * 5.0, 2)
        filters.append(f"hqdn3d=luma_spatial={ls}:chroma_spatial={cs}:luma_tmp={lt}:chroma_tmp={ct}")

    # 2. Color grading: exact 33x33x33 .cube 3D LUT (1:1 parity with DaVinci Resolve Color Page)
    if lut_path is not None and lut_path.is_file():
        escaped = _escape_ffmpeg_filter_path(lut_path)
        filters.append(f"lut3d=file='{escaped}':interp=tetrahedral")
    else:
        # Fallback: Exposure, contrast, gamma, saturation mapped from computed CDL
        avg_slope = sum(cdl.slope) / 3.0
        avg_offset = sum(cdl.offset) / 3.0
        avg_power = sum(cdl.power) / 3.0

        brightness = round(_clamp(avg_offset + (avg_slope - 1.0) * 0.14, -0.18, 0.18), 4)
        contrast = round(_clamp(overrides.contrast_boost, 0.80, 1.35), 4)
        gamma = round(_clamp(1.0 / max(avg_power, 0.5), 0.80, 1.28), 4)
        saturation = round(_clamp(cdl.saturation, 0.72, 1.40), 4)
        filters.append(f"eq=brightness={brightness}:contrast={contrast}:gamma={gamma}:saturation={saturation}")

        # White-balance & warmth colorbalance on midtones/highlights
        r_delta = _clamp((cdl.slope[0] - avg_slope) * 0.65, -0.18, 0.18)
        g_delta = _clamp((cdl.slope[1] - avg_slope) * 0.65, -0.14, 0.14)
        b_delta = _clamp((cdl.slope[2] - avg_slope) * 0.65, -0.18, 0.18)
        if abs(r_delta) > 0.003 or abs(g_delta) > 0.003 or abs(b_delta) > 0.003:
            filters.append(
                f"colorbalance=rm={r_delta:.4f}:gm={g_delta:.4f}:bm={b_delta:.4f}:"
                f"rh={r_delta * 0.5:.4f}:gh={g_delta * 0.5:.4f}:bh={b_delta * 0.5:.4f}"
            )

    # 3. Contrast Adaptive Sharpening (sharpens eyes/hair without harsh halos)
    if overrides.sharpness > 0.01:
        # Slightly restrain sharpening on very noisy frames
        sharp_scale = 0.78 if telemetry.noise_floor_est > 0.022 else 1.0
        cas_strength = round(_clamp(overrides.sharpness * 0.85 * sharp_scale, 0.05, 0.85), 3)
        filters.append(f"cas=strength={cas_strength}")

    # 4. Subtle subject-separation vignette (DSLR optical falloff)
    if overrides.vignette > 0.02:
        angle = round(_clamp(0.18 + overrides.vignette * 0.42, 0.15, math.pi / 4.2), 3)
        filters.append(f"vignette=angle={angle}:mode=forward")

    return ",".join(filters)


def _build_crop_and_scale_vf(
    crop_region: FacecamCropRegion | None,
    max_width: int = 960,
) -> str:
    scale_vf = f"scale='min({max_width},iw)':-2"
    if crop_region is None:
        return scale_vf
    c = crop_region.clamped()
    if c.is_full_frame():
        return scale_vf
    return f"crop=iw*{c.w:.5f}:ih*{c.h:.5f}:iw*{c.x:.5f}:ih*{c.y:.5f},{scale_vf}"


def render_before_after_preview(
    video_path: Path,
    sample_sec: float,
    raw_out: Path,
    enhanced_out: Path,
    filter_chain: str,
    max_width: int = 960,
    crop_region: FacecamCropRegion | None = None,
    full_raw_out: Path | None = None,
) -> tuple[Path, Path]:
    """Render raw and enhanced JPEG preview frames at sample_sec (< 250ms), with optional ROI crop."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found in PATH.")
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    raw_out.parent.mkdir(parents=True, exist_ok=True)
    full_scale_vf = f"scale='min({max_width},iw)':-2"
    crop_scale_vf = _build_crop_and_scale_vf(crop_region, max_width=max_width)

    # Raw frame (cropped to selected FaceCam ROI when specified)
    res_raw = subprocess.run(
        [
            ffmpeg_bin,
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{max(0.0, sample_sec):.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            crop_scale_vf,
            "-q:v",
            "3",
            str(raw_out),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res_raw.returncode != 0 or not raw_out.is_file():
        raise RuntimeError(f"Failed to render raw preview frame: {res_raw.stderr.strip()}")

    # Full uncropped raw frame for interactive FaceCam ROI drag-box UI
    if full_raw_out is not None:
        full_raw_out.parent.mkdir(parents=True, exist_ok=True)
        if crop_region is None or crop_region.clamped().is_full_frame():
            shutil.copyfile(raw_out, full_raw_out)
        else:
            res_full = subprocess.run(
                [
                    ffmpeg_bin,
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-ss",
                    f"{max(0.0, sample_sec):.3f}",
                    "-i",
                    str(video_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    full_scale_vf,
                    "-q:v",
                    "3",
                    str(full_raw_out),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if res_full.returncode != 0 or not full_raw_out.is_file():
                shutil.copyfile(raw_out, full_raw_out)

    # Enhanced frame (cropped to selected FaceCam ROI + 3D LUT / filter chain)
    enh_vf = f"{crop_scale_vf},{filter_chain}" if filter_chain else crop_scale_vf
    res_enh = subprocess.run(
        [
            ffmpeg_bin,
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{max(0.0, sample_sec):.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            enh_vf,
            "-q:v",
            "3",
            str(enhanced_out),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res_enh.returncode != 0 or not enhanced_out.is_file():
        raise RuntimeError(f"Failed to render enhanced preview frame: {res_enh.stderr.strip()}")

    return raw_out, enhanced_out


def render_before_after_preview_from_still(
    still_path: Path,
    raw_out: Path,
    enhanced_out: Path,
    filter_chain: str,
    max_width: int = 960,
    crop_region: FacecamCropRegion | None = None,
    full_raw_out: Path | None = None,
) -> tuple[Path, Path]:
    """Render raw & enhanced JPEG previews from an exported Resolve live still (Compound Clips / Frame & Mask)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found in PATH.")
    if not still_path.is_file():
        raise FileNotFoundError(f"Still image not found: {still_path}")

    raw_out.parent.mkdir(parents=True, exist_ok=True)
    full_scale_vf = f"scale='min({max_width},iw)':-2"
    crop_scale_vf = _build_crop_and_scale_vf(crop_region, max_width=max_width)

    res_raw = subprocess.run(
        [
            ffmpeg_bin,
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-i",
            str(still_path),
            "-frames:v",
            "1",
            "-vf",
            crop_scale_vf,
            "-q:v",
            "3",
            str(raw_out),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res_raw.returncode != 0 or not raw_out.is_file():
        raise RuntimeError(f"Failed to render raw still preview: {res_raw.stderr.strip()}")

    if full_raw_out is not None:
        full_raw_out.parent.mkdir(parents=True, exist_ok=True)
        if crop_region is None or crop_region.clamped().is_full_frame():
            shutil.copyfile(raw_out, full_raw_out)
        else:
            res_full = subprocess.run(
                [
                    ffmpeg_bin,
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(still_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    full_scale_vf,
                    "-q:v",
                    "3",
                    str(full_raw_out),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if res_full.returncode != 0 or not full_raw_out.is_file():
                shutil.copyfile(raw_out, full_raw_out)

    enh_vf = f"{crop_scale_vf},{filter_chain}" if filter_chain else crop_scale_vf
    res_enh = subprocess.run(
        [
            ffmpeg_bin,
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-i",
            str(still_path),
            "-frames:v",
            "1",
            "-vf",
            enh_vf,
            "-q:v",
            "3",
            str(enhanced_out),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res_enh.returncode != 0 or not enhanced_out.is_file():
        raise RuntimeError(f"Failed to render enhanced still preview: {res_enh.stderr.strip()}")

    return raw_out, enhanced_out


def render_mode_b_videotoolbox_clip(
    video_path: Path,
    start_sec: float,
    duration_sec: float,
    output_path: Path,
    filter_chain: str,
) -> Path:
    """Render Mode B polished video-only clip using Apple Silicon hardware VideoToolbox."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found in PATH.")
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    if duration_sec <= 0.04:
        raise ValueError("duration_sec must be greater than 0.04s.")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Prefer h264_videotoolbox (.mov) for instant scrubbing in DaVinci Resolve Free on M2
    base_cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-ss",
        f"{max(0.0, start_sec):.3f}",
        "-t",
        f"{duration_sec:.3f}",
        "-i",
        str(video_path),
        "-an",  # Video-only so original A1 voiceover is never touched
    ]
    if filter_chain:
        base_cmd += ["-vf", filter_chain]

    # Prefer visually lossless Apple ProRes 422 HQ (10-bit 4:2:2) for zero quality drop in DaVinci Resolve
    prores_cmd = base_cmd + [
        "-c:v",
        "prores_ks",
        "-profile:v",
        "3",
        "-pix_fmt",
        "yuv422p10le",
        "-vendor",
        "apl0",
        str(output_path),
    ]
    proc_pr = subprocess.run(prores_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300, check=False)
    if proc_pr.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0:
        return output_path

    # High-bitrate Apple Silicon hardware VideoToolbox fallback (45 Mbps)
    vt_cmd = base_cmd + [
        "-c:v",
        "h264_videotoolbox",
        "-b:v",
        "45M",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    proc = subprocess.run(vt_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300, check=False)
    if proc.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0:
        return output_path

    # Visually lossless libx264 fallback (CRF 14)
    fb_cmd = base_cmd + [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "14",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    proc_fb = subprocess.run(fb_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300, check=False)
    if proc_fb.returncode != 0 or not output_path.is_file():
        raise RuntimeError(f"FFmpeg Mode B render failed: {proc_fb.stderr.strip()}")
    return output_path
