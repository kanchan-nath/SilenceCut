"""Smooth Dynamic Zoom mathematical curve engine & native DaVinci Resolve Fusion expression builder.

Generates C²-continuous easing curves (Perlin smootherstep, raised-cosine, cubic smoothstep)
for Hold -> Smooth Zoom In -> Hold -> Smooth Zoom Out and Continuous Breathe animations.
Zero external rendered files: expressions live natively inside DaVinci Resolve Fusion Transform nodes.
"""

from __future__ import annotations

import math

from app.core.dynamic_zoom_schemas import (
    DynamicZoomCurvePoint,
    DynamicZoomParams,
    DynamicZoomPresetInfo,
    ZoomEasing,
    ZoomEdgeMode,
)

EDGE_MODE_TO_FUSION_INT: dict[ZoomEdgeMode, int] = {
    "Canvas": 0,
    "Duplicate": 2,
    "Mirror": 3,
}

DYNAMIC_ZOOM_PRESETS: list[DynamicZoomPresetInfo] = [
    DynamicZoomPresetInfo(
        id="creator_hold_zoom",
        name="Creator Hold & Zoom",
        tagline="Hold → Smooth In → Hold → Smooth Out",
        description="Holds at 1.00×, eases smoothly to 1.08×, pauses briefly, then glides back out with Perlin C² smoothness.",
        params=DynamicZoomParams(
            preset_id="creator_hold_zoom",
            pattern="hold_zoom_hold",
            easing="smootherstep",
            min_zoom=1.00,
            max_zoom=1.08,
            hold_out_sec=2.0,
            zoom_in_sec=1.6,
            hold_in_sec=1.2,
            zoom_out_sec=1.6,
            cycle_sec=6.4,
            center_x=0.50,
            center_y=0.54,
            edge_mode="Duplicate",
        ),
    ),
    DynamicZoomPresetInfo(
        id="shorts_snappy",
        name="Shorts Snappy Pulse",
        tagline="Fast Hold & Zoom · 4s rhythm",
        description="Tight short-form cadence for Reels & YouTube Shorts (1.00× → 1.10×) with silky cosine ease-in-out.",
        params=DynamicZoomParams(
            preset_id="shorts_snappy",
            pattern="hold_zoom_hold",
            easing="cosine",
            min_zoom=1.00,
            max_zoom=1.10,
            hold_out_sec=1.2,
            zoom_in_sec=1.0,
            hold_in_sec=0.8,
            zoom_out_sec=1.0,
            cycle_sec=4.0,
            center_x=0.50,
            center_y=0.54,
            edge_mode="Duplicate",
        ),
    ),
    DynamicZoomPresetInfo(
        id="subtle_breathe",
        name="Subtle Breathe",
        tagline="Continuous gentle cosine drift",
        description="Ultra-subtle continuous 1.00× → 1.06× camera breathing across long talking-head segments.",
        params=DynamicZoomParams(
            preset_id="subtle_breathe",
            pattern="continuous_breathe",
            easing="cosine",
            min_zoom=1.00,
            max_zoom=1.06,
            hold_out_sec=0.0,
            zoom_in_sec=4.0,
            hold_in_sec=0.0,
            zoom_out_sec=4.0,
            cycle_sec=8.0,
            center_x=0.50,
            center_y=0.54,
            edge_mode="Duplicate",
        ),
    ),
    DynamicZoomPresetInfo(
        id="gentle_punch",
        name="Punch & Relax Out",
        tagline="Quick smooth in · slow glide out",
        description="Emphasizes key moments with a smooth 0.9s push-in to 1.09× followed by a relaxed 2.4s glide back out.",
        params=DynamicZoomParams(
            preset_id="gentle_punch",
            pattern="punch_ease",
            easing="smootherstep",
            min_zoom=1.00,
            max_zoom=1.09,
            hold_out_sec=2.2,
            zoom_in_sec=0.9,
            hold_in_sec=0.6,
            zoom_out_sec=2.4,
            cycle_sec=6.1,
            center_x=0.50,
            center_y=0.54,
            edge_mode="Duplicate",
        ),
    ),
]


def apply_easing(u: float, easing: ZoomEasing) -> float:
    """Map linear progress u in [0, 1] to a smooth ease-in-out value in [0, 1]."""
    x = max(0.0, min(1.0, float(u)))
    if easing == "smootherstep":
        return x * x * x * (x * (x * 6.0 - 15.0) + 10.0)
    if easing == "cosine":
        return 0.5 - 0.5 * math.cos(math.pi * x)
    # smoothstep
    return x * x * (3.0 - 2.0 * x)


def compute_total_cycle_sec(params: DynamicZoomParams) -> float:
    """Return the exact period (seconds) of one complete zoom-in / zoom-out cycle."""
    if params.pattern == "continuous_breathe":
        return round(max(1.5, float(params.cycle_sec)), 4)
    total = (
        max(0.0, float(params.hold_out_sec))
        + max(0.25, float(params.zoom_in_sec))
        + max(0.0, float(params.hold_in_sec))
        + max(0.25, float(params.zoom_out_sec))
    )
    return round(max(0.5, total), 4)


def evaluate_zoom_at_time(t_sec: float, params: DynamicZoomParams) -> tuple[float, str]:
    """Evaluate exact zoom factor and phase label at timestamp t_sec.

    Matches the Fusion Lua expression frame-for-frame.
    """
    delta = max(0.0, float(params.max_zoom) - float(params.min_zoom))
    if t_sec < params.start_delay_sec:
        return round(params.min_zoom, 6), "delay"

    t = max(0.0, float(t_sec) - float(params.start_delay_sec))
    period = compute_total_cycle_sec(params)
    p = t - math.floor(t / period) * period

    if params.pattern == "continuous_breathe":
        half = period * 0.5
        if p < half:
            u = apply_easing(p / half, params.easing)
            phase = "zoom_in"
        else:
            u = 1.0 - apply_easing((p - half) / half, params.easing)
            phase = "zoom_out"
        return round(params.min_zoom + delta * u, 6), phase

    t1 = max(0.0, float(params.hold_out_sec))
    t2 = t1 + max(0.25, float(params.zoom_in_sec))
    t3 = t2 + max(0.0, float(params.hold_in_sec))
    z_in = max(0.25, float(params.zoom_in_sec))
    z_out = max(0.25, float(params.zoom_out_sec))

    if p < t1:
        u = 0.0
        phase = "hold_out"
    elif p < t2:
        u = apply_easing((p - t1) / z_in, params.easing)
        phase = "zoom_in"
    elif p < t3:
        u = 1.0
        phase = "hold_in"
    else:
        u = 1.0 - apply_easing((p - t3) / z_out, params.easing)
        phase = "zoom_out"

    return round(params.min_zoom + delta * u, 6), phase


def sample_zoom_curve(
    params: DynamicZoomParams,
    preview_duration_sec: float = 14.0,
    sample_count: int = 120,
) -> list[DynamicZoomCurvePoint]:
    """Sample the zoom curve across preview_duration_sec for UI plotting and verification."""
    n = max(2, int(sample_count))
    dur = max(0.5, float(preview_duration_sec))
    points: list[DynamicZoomCurvePoint] = []
    for i in range(n):
        t = (dur * i) / (n - 1)
        z, phase = evaluate_zoom_at_time(t, params)
        points.append(
            DynamicZoomCurvePoint(
                time_sec=round(t, 3),
                zoom=round(z, 5),
                phase=phase,
            )
        )
    return points


def _lua_easing_expr(var_name: str, easing: ZoomEasing) -> str:
    """Return a pure-Lua easing expression operating on normalized [0, 1] variable var_name."""
    if easing == "smootherstep":
        return f"({var_name}*{var_name}*{var_name}*({var_name}*({var_name}*6.0 - 15.0) + 10.0))"
    if easing == "cosine":
        return f"(0.5 - 0.5*math.cos(math.pi*{var_name}))"
    return f"({var_name}*{var_name}*(3.0 - 2.0*{var_name}))"


def build_fusion_size_expression(
    params: DynamicZoomParams,
    fps: float = 24.0,
    render_start_expr: str = "0",
) -> str:
    """Build a self-contained DaVinci Resolve Fusion Lua Simple Expression for Transform.Size.

    Accepts `render_start_expr` (e.g. `"0"` for preview or `"__RENDER_START__"` which
    `SilenceCut.lua` replaces with the clip's exact numeric `COMPN_RenderStart` frame)
    so the expression never depends on `comp.RenderStart` being exposed in the Fusion
    Simple Expression sandbox.
    """
    safe_fps = max(12.0, min(120.0, float(fps)))
    min_z = round(float(params.min_zoom), 5)
    delta = round(max(0.0, float(params.max_zoom) - float(params.min_zoom)), 5)
    delay = round(max(0.0, float(params.start_delay_sec)), 4)
    period = compute_total_cycle_sec(params)
    ease_x = _lua_easing_expr("x", params.easing)
    start_tok = (render_start_expr or "0").strip()

    if params.pattern == "continuous_breathe":
        half = round(period * 0.5, 4)
        return (
            f":local t = (time - {start_tok}) / {safe_fps:.4f} - {delay:.4f}; "
            f"if t <= 0.0 then return {min_z:.5f} end; "
            f"local p = t - math.floor(t / {period:.4f}) * {period:.4f}; "
            f"local u = 0.0; "
            f"if p < {half:.4f} then "
            f"local x = p / {half:.4f}; u = {ease_x} "
            f"else "
            f"local x = (p - {half:.4f}) / {half:.4f}; u = 1.0 - {ease_x} "
            f"end; "
            f"return {min_z:.5f} + {delta:.5f} * u"
        )

    t1 = round(max(0.0, float(params.hold_out_sec)), 4)
    z_in = round(max(0.25, float(params.zoom_in_sec)), 4)
    t2 = round(t1 + z_in, 4)
    t3 = round(t2 + max(0.0, float(params.hold_in_sec)), 4)
    z_out = round(max(0.25, float(params.zoom_out_sec)), 4)

    return (
        f":local t = (time - {start_tok}) / {safe_fps:.4f} - {delay:.4f}; "
        f"if t <= 0.0 then return {min_z:.5f} end; "
        f"local p = t - math.floor(t / {period:.4f}) * {period:.4f}; "
        f"local u = 0.0; "
        f"if p < {t1:.4f} then u = 0.0 "
        f"elseif p < {t2:.4f} then local x = (p - {t1:.4f}) / {z_in:.4f}; u = {ease_x} "
        f"elseif p < {t3:.4f} then u = 1.0 "
        f"else local x = (p - {t3:.4f}) / {z_out:.4f}; u = 1.0 - {ease_x} "
        f"end; "
        f"return {min_z:.5f} + {delta:.5f} * u"
    )
