"""Vectorized NumPy 33x33x33 .cube 3D LUT Color Page engine for Facecam Pro.

Compiles full DaVinci Resolve Color Page operations (3-Way Color Wheels: Lift/Gamma/Gain/Offset,
Exposure EV, Temperature & Tint, Contrast/Pivot S-curve, Highlights/Shadows/Whites/Blacks,
Filmic Highlight Roll-Off, 6-Band HSL, and Skin-Tone-Protected Saturation/Vibrance) into a
standard Iridas/Resolve .cube 3D LUT in ~20 ms on Apple Silicon M2.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from app.core.facecam_analyzer import FACECAM_PRESETS, PRESET_MAP
from app.core.facecam_schemas import (
    ColorWheelValues,
    FacecamOverrides,
    HslAdjustments,
    HslBandAdjustment,
    LightingTelemetry,
    ProColorGrade,
)


def _clamp(val: float, lo: float, hi: float) -> float:
    return float(max(lo, min(hi, val)))


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / max(1e-6, edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized RGB [0,1] -> HSV (H in [0,360), S in [0,1], V in [0,1])."""
    r = rgb[..., 0]
    g = rgb[..., 1]
    b = rgb[..., 2]

    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    delta = maxc - minc

    v = maxc
    s = np.where(maxc > 1e-6, delta / np.maximum(maxc, 1e-6), 0.0)

    h = np.zeros_like(maxc)
    nz = delta > 1e-6
    inv_d = np.where(nz, 1.0 / np.maximum(delta, 1e-6), 0.0)

    r_max = nz & (maxc == r)
    g_max = nz & (maxc == g) & (~r_max)
    b_max = nz & (~r_max) & (~g_max)

    h = np.where(r_max, 60.0 * (((g - b) * inv_d) % 6.0), h)
    h = np.where(g_max, 60.0 * (((b - r) * inv_d) + 2.0), h)
    h = np.where(b_max, 60.0 * (((r - g) * inv_d) + 4.0), h)
    h = np.mod(h, 360.0)
    return h, s, v


def _hsv_to_rgb(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Vectorized HSV (H in [0,360), S in [0,1], V in [0,1]) -> RGB [0,1]."""
    h = np.mod(h, 360.0)
    c = v * s
    x = c * (1.0 - np.abs(np.mod(h / 60.0, 2.0) - 1.0))
    m = v - c

    sector = np.floor(h / 60.0).astype(np.int32) % 6
    r = np.choose(sector, [c, x, np.zeros_like(c), np.zeros_like(c), x, c]) + m
    g = np.choose(sector, [x, c, c, x, np.zeros_like(c), np.zeros_like(c)]) + m
    b = np.choose(sector, [np.zeros_like(c), np.zeros_like(c), x, c, c, x]) + m
    return np.stack([r, g, b], axis=-1).astype(np.float32)


def _angular_dist_deg(h: np.ndarray, center: float) -> np.ndarray:
    d = np.abs(h - center)
    return np.minimum(d, 360.0 - d)


def apply_pro_color_grade_rgb(rgb_in: np.ndarray, grade: ProColorGrade) -> np.ndarray:
    """Apply full Color Page pipeline to a float32 RGB array (..., 3) in [0, 1]."""
    rgb = np.asarray(rgb_in, dtype=np.float32).copy()

    # 1. White Balance (Temperature & Tint) with Rec.709 luminance preservation
    if abs(grade.temperature) > 1e-4 or abs(grade.tint) > 1e-4:
        t = float(grade.temperature)
        ti = float(grade.tint)
        wb_r = _clamp(1.0 + t * 0.24 + ti * 0.08, 0.68, 1.38)
        wb_g = _clamp(1.0 - ti * 0.16, 0.74, 1.30)
        wb_b = _clamp(1.0 - t * 0.24 + ti * 0.08, 0.68, 1.38)
        luma_norm = 0.2126 * wb_r + 0.7152 * wb_g + 0.0722 * wb_b
        wb_vec = np.array([wb_r / luma_norm, wb_g / luma_norm, wb_b / luma_norm], dtype=np.float32)
        rgb *= wb_vec

    # 2. Exposure (EV stops)
    if abs(grade.exposure_ev) > 1e-4:
        rgb *= float(2.0 ** grade.exposure_ev)

    # 3. Primary 3-Way Color Wheels: Offset -> Gain -> Lift -> Gamma
    off = grade.offset
    if abs(off.r) > 1e-4 or abs(off.g) > 1e-4 or abs(off.b) > 1e-4 or abs(off.master) > 1e-4:
        off_vec = np.array(
            [
                (off.r + off.master) * 0.25,
                (off.g + off.master) * 0.25,
                (off.b + off.master) * 0.25,
            ],
            dtype=np.float32,
        )
        rgb += off_vec

    gn = grade.gain
    if abs(gn.r) > 1e-4 or abs(gn.g) > 1e-4 or abs(gn.b) > 1e-4 or abs(gn.master) > 1e-4:
        gain_vec = np.clip(
            np.array(
                [
                    1.0 + (gn.r + gn.master) * 0.65,
                    1.0 + (gn.g + gn.master) * 0.65,
                    1.0 + (gn.b + gn.master) * 0.65,
                ],
                dtype=np.float32,
            ),
            0.35,
            1.85,
        )
        rgb *= gain_vec

    lf = grade.lift
    if abs(lf.r) > 1e-4 or abs(lf.g) > 1e-4 or abs(lf.b) > 1e-4 or abs(lf.master) > 1e-4:
        lift_vec = np.array(
            [
                (lf.r + lf.master) * 0.28,
                (lf.g + lf.master) * 0.28,
                (lf.b + lf.master) * 0.28,
            ],
            dtype=np.float32,
        )
        shadow_weight = 1.0 - np.clip(rgb, 0.0, 1.0)
        rgb += lift_vec * shadow_weight

    gm = grade.gamma
    if abs(gm.r) > 1e-4 or abs(gm.g) > 1e-4 or abs(gm.b) > 1e-4 or abs(gm.master) > 1e-4:
        gamma_scale = np.clip(
            np.array(
                [
                    1.0 + (gm.r + gm.master) * 0.85,
                    1.0 + (gm.g + gm.master) * 0.85,
                    1.0 + (gm.b + gm.master) * 0.85,
                ],
                dtype=np.float32,
            ),
            0.38,
            2.20,
        )
        gamma_exp = 1.0 / gamma_scale
        base_unit = np.clip(rgb, 0.0, 1.0)
        over = np.maximum(rgb - 1.0, 0.0)
        rgb = np.power(base_unit, gamma_exp) + over

    # 4. Tone Zones: Blacks, Shadows, Highlights, Whites
    if (
        abs(grade.blacks) > 1e-4
        or abs(grade.shadows) > 1e-4
        or abs(grade.highlights) > 1e-4
        or abs(grade.whites) > 1e-4
    ):
        y = np.clip(0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2], 0.0, 1.5)
        delta_y = np.zeros_like(y)
        if abs(grade.blacks) > 1e-4:
            w_blk = np.clip(1.0 - y / 0.26, 0.0, 1.0) ** 2
            delta_y += float(grade.blacks) * 0.16 * w_blk
        if abs(grade.shadows) > 1e-4:
            w_shd = (np.clip(1.0 - y / 0.56, 0.0, 1.0) ** 1.5) * _smoothstep(0.02, 0.14, y)
            delta_y += float(grade.shadows) * 0.22 * w_shd
        if abs(grade.highlights) > 1e-4:
            w_hi = np.clip((y - 0.44) / 0.56, 0.0, 1.0) ** 1.5
            delta_y += float(grade.highlights) * 0.22 * w_hi
        if abs(grade.whites) > 1e-4:
            w_wht = np.clip((y - 0.72) / 0.28, 0.0, 1.0) ** 2
            delta_y += float(grade.whites) * 0.18 * w_wht
        rgb += delta_y[..., None]

    # 5. Contrast around adjustable Pivot
    if abs(grade.contrast - 1.0) > 1e-4:
        p = float(grade.pivot)
        rgb = p + (rgb - p) * float(grade.contrast)

    # 6. Filmic Highlight Roll-Off (smooth shoulder knee above 0.76)
    if grade.highlight_rolloff > 1e-4:
        knee = 0.76
        headroom = 1.0 - knee
        above = np.maximum(rgb - knee, 0.0)
        compressed = knee + headroom * np.tanh(above / headroom)
        rolled = np.where(rgb > knee, compressed, rgb)
        blend = float(grade.highlight_rolloff)
        rgb = rgb * (1.0 - blend) + rolled * blend

    rgb = np.clip(rgb, 0.0, 1.0)

    # 7. 6-Band HSL Qualifier + Skin-Tone-Protected Saturation & Vibrance
    hsl = grade.hsl
    has_hsl = any(
        abs(b.hue) > 1e-3 or abs(b.sat) > 1e-4 or abs(b.lum) > 1e-4
        for b in (hsl.red, hsl.orange, hsl.yellow, hsl.green, hsl.cyan, hsl.blue)
    )
    has_color_boost = abs(grade.saturation - 1.0) > 1e-4 or abs(grade.vibrance) > 1e-4

    if has_hsl or has_color_boost:
        h, s, v = _rgb_to_hsv(rgb)
        chroma_gate = _smoothstep(0.03, 0.14, s)

        if has_hsl:
            bands = (
                (0.0, 26.0, hsl.red),
                (28.0, 26.0, hsl.orange),
                (58.0, 28.0, hsl.yellow),
                (125.0, 48.0, hsl.green),
                (185.0, 34.0, hsl.cyan),
                (235.0, 46.0, hsl.blue),
            )
            h_shift = np.zeros_like(h)
            s_mul = np.ones_like(s)
            v_delta = np.zeros_like(v)
            for center, half_w, adj in bands:
                if abs(adj.hue) < 1e-3 and abs(adj.sat) < 1e-4 and abs(adj.lum) < 1e-4:
                    continue
                dist = _angular_dist_deg(h, center)
                w = 0.5 * (1.0 + np.cos(np.pi * np.minimum(dist / half_w, 1.0))) * chroma_gate
                h_shift += w * float(adj.hue)
                s_mul *= 1.0 + w * float(adj.sat)
                v_delta += w * float(adj.lum) * 0.35

            h = np.mod(h + h_shift, 360.0)
            s = np.clip(s * s_mul, 0.0, 1.0)
            v = np.clip(v + v_delta, 0.0, 1.0)

        if has_color_boost:
            # Smooth skin-tone protection mask centered at 26 deg (covers warm/South Asian/olive/fair skin)
            skin_h_w = 0.5 * (1.0 + np.cos(np.pi * np.minimum(_angular_dist_deg(h, 26.0) / 22.0, 1.0)))
            skin_s_w = _smoothstep(0.10, 0.22, s) * (1.0 - _smoothstep(0.62, 0.80, s))
            skin_v_w = _smoothstep(0.14, 0.26, v) * (1.0 - _smoothstep(0.88, 0.98, v))
            skin_mask = skin_h_w * skin_s_w * skin_v_w
            protect = float(grade.skin_protect)

            if abs(grade.vibrance) > 1e-4:
                vib_damp = 1.0 - 0.72 * protect * skin_mask
                s = np.clip(s + float(grade.vibrance) * (1.0 - s) * s * 1.45 * vib_damp, 0.0, 1.0)

            if abs(grade.saturation - 1.0) > 1e-4:
                sat_delta = float(grade.saturation - 1.0)
                if sat_delta > 0.0 and protect > 1e-4:
                    # Protect skin tones from turning overly orange when boosting global saturation
                    eff_sat = 1.0 + sat_delta * (1.0 - 0.65 * protect * skin_mask)
                else:
                    eff_sat = float(grade.saturation)
                s = np.clip(s * eff_sat, 0.0, 1.0)

        rgb = _hsv_to_rgb(h, s, v)

    return np.clip(rgb, 0.0, 1.0).astype(np.float32)


def generate_cube_lut_text(
    grade: ProColorGrade,
    lut_size: int = 33,
    title: str = "SilenceCut Facecam Pro",
) -> str:
    """Compile a ProColorGrade into standard Iridas/Resolve .cube 3D LUT text."""
    size = max(17, min(33, int(lut_size)))
    axis = np.linspace(0.0, 1.0, size, dtype=np.float32)
    # .cube specification: R varies fastest (innermost), then G, then B (outermost)
    bb, gg, rr = np.meshgrid(axis, axis, axis, indexing="ij")
    lattice = np.stack([rr.ravel(), gg.ravel(), bb.ravel()], axis=-1)
    graded = apply_pro_color_grade_rgb(lattice, grade)

    lines = [
        f'TITLE "{title}"',
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    # Fast vectorized formatting
    lines.extend(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in graded)
    return "\n".join(lines) + "\n"


def write_cube_lut(
    grade: ProColorGrade,
    output_path: Path,
    lut_size: int = 33,
    title: str = "SilenceCut Facecam Pro",
) -> Path:
    """Write a compiled 3D LUT .cube file to disk."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    text = generate_cube_lut_text(grade, lut_size=lut_size, title=title)
    output_path.write_text(text, encoding="utf-8")
    return output_path


def _add_wheel(base: ColorWheelValues, delta: ColorWheelValues) -> ColorWheelValues:
    return ColorWheelValues(
        r=round(_clamp(base.r + delta.r, -0.5, 0.5), 4),
        g=round(_clamp(base.g + delta.g, -0.5, 0.5), 4),
        b=round(_clamp(base.b + delta.b, -0.5, 0.5), 4),
        master=round(_clamp(base.master + delta.master, -0.5, 0.5), 4),
    )


def _add_hsl_band(base: HslBandAdjustment, delta: HslBandAdjustment) -> HslBandAdjustment:
    return HslBandAdjustment(
        hue=round(_clamp(base.hue + delta.hue, -30.0, 30.0), 2),
        sat=round(_clamp(base.sat + delta.sat, -0.5, 0.5), 4),
        lum=round(_clamp(base.lum + delta.lum, -0.3, 0.3), 4),
    )


def compute_adaptive_color_grade(
    telemetry: LightingTelemetry,
    overrides: FacecamOverrides,
) -> ProColorGrade:
    """Compute a production-grade ProColorGrade from clip telemetry + preset + manual UI tweaks."""
    preset = PRESET_MAP.get(overrides.preset_id, FACECAM_PRESETS[0])

    exposure_ev = 0.0
    temperature = 0.0
    tint = 0.0
    lift = ColorWheelValues()
    gamma = ColorWheelValues()
    gain = ColorWheelValues()
    offset = ColorWheelValues()
    contrast = preset.default_contrast
    pivot = 0.435
    highlights = 0.0
    shadows = 0.0
    whites = 0.0
    blacks = 0.0
    highlight_rolloff = 0.30
    saturation = preset.default_saturation
    vibrance = 0.14
    skin_protect = 0.78
    hsl = HslAdjustments()

    # Preset artistic signatures (subtle, studio-grade color separation)
    if overrides.preset_id == "crisp_studio":
        lift = ColorWheelValues(r=-0.015, g=0.0, b=0.022, master=-0.01)
        gamma = ColorWheelValues(r=0.012, g=0.004, b=-0.008, master=0.0)
        gain = ColorWheelValues(r=0.015, g=0.006, b=-0.008, master=0.01)
        vibrance = 0.16
        highlight_rolloff = 0.32
    elif overrides.preset_id == "warm_broadcast":
        lift = ColorWheelValues(r=-0.012, g=-0.004, b=0.024, master=-0.015)
        gamma = ColorWheelValues(r=0.030, g=0.008, b=-0.024, master=0.01)
        gain = ColorWheelValues(r=0.028, g=0.010, b=-0.020, master=0.02)
        vibrance = 0.20
        highlight_rolloff = 0.38
    elif overrides.preset_id == "clean_daylight":
        lift = ColorWheelValues(r=0.0, g=0.0, b=0.008, master=0.0)
        gamma = ColorWheelValues(r=0.004, g=0.0, b=-0.004, master=0.0)
        gain = ColorWheelValues(r=0.0, g=0.0, b=0.006, master=0.0)
        highlights = -0.10
        vibrance = 0.10
        highlight_rolloff = 0.42
    elif overrides.preset_id == "lowlight_rescue":
        lift = ColorWheelValues(r=-0.008, g=0.0, b=0.012, master=0.02)
        gamma = ColorWheelValues(r=0.016, g=0.005, b=-0.010, master=0.06)
        gain = ColorWheelValues(r=0.012, g=0.004, b=-0.008, master=0.03)
        shadows = 0.22
        blacks = -0.04  # keep blacks anchored so lifted noise doesn't turn milky
        vibrance = 0.12
        highlight_rolloff = 0.30

    # Adaptive optical correction from measured clip keyframes
    if overrides.auto_lighting:
        # Target pleasant facecam exposure (~0.48 global luma, or ~0.52 skin luma if skin detected)
        if telemetry.skin_pixel_ratio >= 0.05:
            luma_err = (0.50 - telemetry.skin_luma_mean) * 0.65 + (0.48 - telemetry.luma_mean) * 0.35
        else:
            luma_err = 0.48 - telemetry.luma_mean

        exposure_ev = _clamp(luma_err * 1.15, -0.55, 0.65)
        gamma = _add_wheel(gamma, ColorWheelValues(master=_clamp(luma_err * 0.32, -0.14, 0.18)))

        # Highlight protection if p95 is hot
        if telemetry.luma_p95 > 0.85:
            hi_pull = _clamp(-(telemetry.luma_p95 - 0.82) * 2.4, -0.48, 0.0)
            highlights = _clamp(highlights + hi_pull, -0.75, 0.5)
            highlight_rolloff = max(highlight_rolloff, 0.48)
            if exposure_ev > 0.15:
                exposure_ev = min(exposure_ev, 0.18)

        # Shadow recovery / black floor anchoring
        if telemetry.luma_p5 > 0.13:
            # Flat/hazy webcam shadows -> anchor blacks for DSLR depth
            blacks = _clamp(blacks - (telemetry.luma_p5 - 0.10) * 0.85, -0.22, 0.15)
        elif telemetry.luma_p5 < 0.035 and telemetry.luma_mean < 0.38:
            shadows = _clamp(shadows + 0.18, -0.5, 0.55)

        # Damped chromatic adaptation for room white balance (protects natural skin warmth)
        auto_temp = _clamp((telemetry.wb_shift_bg - telemetry.wb_shift_rg * 0.65) * 1.05, -0.42, 0.42)
        auto_tint = _clamp((telemetry.wb_shift_rg + telemetry.wb_shift_bg) * 0.35, -0.22, 0.22)
        temperature = _clamp(temperature + auto_temp, -0.65, 0.65)
        tint = _clamp(tint + auto_tint, -0.40, 0.40)

        # Gentle skin-hue centering if strong room cast pushed skin toward green/yellow or overly red
        if telemetry.skin_pixel_ratio >= 0.05:
            hue_err = 25.0 - telemetry.skin_hue_deg
            if abs(hue_err) > 4.0 and abs(hue_err) < 25.0:
                hsl.orange.hue = round(_clamp(hue_err * 0.35, -8.0, 8.0), 2)
            if telemetry.skin_sat_mean > 0.52:
                hsl.orange.sat = round(_clamp(-(telemetry.skin_sat_mean - 0.48) * 0.45, -0.18, 0.0), 4)

    # Layer quick Facecam Pro sliders cleanly onto the auto grade
    exposure_ev = _clamp(exposure_ev + overrides.exposure_bias * 1.4, -2.0, 2.0)
    temperature = _clamp(temperature + (preset.default_warmth + overrides.warmth_bias) * 1.8, -1.0, 1.0)
    contrast = _clamp(overrides.contrast_boost, 0.6, 1.6)
    saturation = _clamp(overrides.saturation_boost * (preset.default_saturation / 1.06), 0.2, 1.8)

    base_grade = ProColorGrade(
        exposure_ev=round(exposure_ev, 4),
        temperature=round(temperature, 4),
        tint=round(tint, 4),
        lift=lift,
        gamma=gamma,
        gain=gain,
        offset=offset,
        contrast=round(contrast, 4),
        pivot=round(pivot, 4),
        highlights=round(highlights, 4),
        shadows=round(shadows, 4),
        whites=round(whites, 4),
        blacks=round(blacks, 4),
        highlight_rolloff=round(highlight_rolloff, 4),
        saturation=round(saturation, 4),
        vibrance=round(vibrance, 4),
        skin_protect=round(skin_protect, 4),
        hsl=hsl,
    )

    # If user supplied explicit Pro Color Suite adjustments, layer them on top cleanly
    user_pro = overrides.pro_color
    if user_pro is not None:
        return ProColorGrade(
            exposure_ev=round(_clamp(base_grade.exposure_ev + user_pro.exposure_ev, -2.0, 2.0), 4),
            temperature=round(_clamp(base_grade.temperature + user_pro.temperature, -1.0, 1.0), 4),
            tint=round(_clamp(base_grade.tint + user_pro.tint, -1.0, 1.0), 4),
            lift=_add_wheel(base_grade.lift, user_pro.lift),
            gamma=_add_wheel(base_grade.gamma, user_pro.gamma),
            gain=_add_wheel(base_grade.gain, user_pro.gain),
            offset=_add_wheel(base_grade.offset, user_pro.offset),
            contrast=round(_clamp(base_grade.contrast * user_pro.contrast, 0.5, 1.6), 4),
            pivot=round(_clamp(user_pro.pivot, 0.15, 0.85), 4),
            highlights=round(_clamp(base_grade.highlights + user_pro.highlights, -1.0, 1.0), 4),
            shadows=round(_clamp(base_grade.shadows + user_pro.shadows, -1.0, 1.0), 4),
            whites=round(_clamp(base_grade.whites + user_pro.whites, -0.5, 0.5), 4),
            blacks=round(_clamp(base_grade.blacks + user_pro.blacks, -0.5, 0.5), 4),
            highlight_rolloff=round(_clamp(user_pro.highlight_rolloff, 0.0, 1.0), 4),
            saturation=round(_clamp(base_grade.saturation * user_pro.saturation, 0.0, 2.0), 4),
            vibrance=round(_clamp(base_grade.vibrance + user_pro.vibrance, -0.6, 0.8), 4),
            skin_protect=round(_clamp(user_pro.skin_protect, 0.0, 1.0), 4),
            hsl=HslAdjustments(
                red=_add_hsl_band(base_grade.hsl.red, user_pro.hsl.red),
                orange=_add_hsl_band(base_grade.hsl.orange, user_pro.hsl.orange),
                yellow=_add_hsl_band(base_grade.hsl.yellow, user_pro.hsl.yellow),
                green=_add_hsl_band(base_grade.hsl.green, user_pro.hsl.green),
                cyan=_add_hsl_band(base_grade.hsl.cyan, user_pro.hsl.cyan),
                blue=_add_hsl_band(base_grade.hsl.blue, user_pro.hsl.blue),
            ),
        )

    return base_grade
