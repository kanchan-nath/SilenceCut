"""Core engine for SilenceCut Screen Zoom & Pan Focus Animator (Tab 20).

Handles:
- 2-point default + multi-waypoint (3..8 points) smooth keyframe planning
- UI (top-left) -> DaVinci Fusion (bottom-left) coordinate conversion
- Emphasis mode geometry (zoom_only, spotlight_dim, highlight_box)
- Built-in synthesized 48kHz stereo smooth whoosh & subtle UI focus SFX WAVs
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Any

import numpy as np

from app.core.frame_mask_engine import hex_to_rgb_floats
from app.core.screen_focus_schemas import (
    FocusWaypoint,
    ScreenFocusParams,
    ScreenFocusPresetInfo,
    ScreenFocusSfxPresetInfo,
    SfxPresetId,
)

SCREEN_FOCUS_PRESETS: list[ScreenFocusPresetInfo] = [
    ScreenFocusPresetInfo(
        id="gmail_left_to_right",
        name="Email / Row Scan (L → R)",
        tagline="Zoom in, smoothly pan left-to-right across a row, zoom out",
        description=(
            "Ideal for macOS Gmail headers (To / Info / Admin), dashboard rows, "
            "or browser address bars. Zooms in, glides left-to-right, and returns cleanly."
        ),
        params=ScreenFocusParams(
            preset_id="gmail_left_to_right",
            waypoints=[
                FocusWaypoint(x=0.26, y=0.34, zoom=1.6, hold_sec=0.35),
                FocusWaypoint(x=0.72, y=0.34, zoom=1.6, hold_sec=0.35),
            ],
            zoom_in_sec=0.50,
            pan_sec=1.40,
            zoom_out_sec=0.50,
            emphasis_mode="spotlight_dim",
            dim_opacity=0.62,
            focus_box_width=0.34,
            focus_box_height=0.18,
            sfx_preset="soft_whoosh",
        ),
    ),
    ScreenFocusPresetInfo(
        id="code_highlight_pan",
        name="Code / UI Highlight Box",
        tagline="Crisp amber border + smooth zoom & pan across code or UI",
        description=(
            "Draws a glowing highlight border around the target region while smoothly "
            "zooming and panning across lines of code or terminal output."
        ),
        params=ScreenFocusParams(
            preset_id="code_highlight_pan",
            waypoints=[
                FocusWaypoint(x=0.30, y=0.40, zoom=1.6, hold_sec=0.30),
                FocusWaypoint(x=0.68, y=0.55, zoom=1.6, hold_sec=0.30),
            ],
            zoom_in_sec=0.45,
            pan_sec=1.30,
            zoom_out_sec=0.45,
            emphasis_mode="highlight_box",
            focus_box_width=0.38,
            focus_box_height=0.22,
            highlight_color="#F59E0B",
            highlight_border_px=5.0,
            sfx_preset="crisp_ui_whoosh",
        ),
    ),
    ScreenFocusPresetInfo(
        id="clean_cinematic_zoom",
        name="Pure Clean Zoom & Glide",
        tagline="Zero overlay — ultra-sharp Lanczos zoom & pan only",
        description=(
            "Pure native Fusion Transform zoom and smooth pan with no dimming or border, "
            "great for clean macOS product demos."
        ),
        params=ScreenFocusParams(
            preset_id="clean_cinematic_zoom",
            waypoints=[
                FocusWaypoint(x=0.35, y=0.42, zoom=1.6, hold_sec=0.40),
                FocusWaypoint(x=0.65, y=0.42, zoom=1.6, hold_sec=0.40),
            ],
            zoom_in_sec=0.55,
            pan_sec=1.50,
            zoom_out_sec=0.55,
            emphasis_mode="zoom_only",
            sfx_preset="cinematic_glide",
        ),
    ),
    ScreenFocusPresetInfo(
        id="three_step_tour",
        name="3-Point macOS UI Tour",
        tagline="Sidebar → Header → Action Button multi-waypoint tour",
        description=(
            "Visits 3 distinct points on your macOS screenshot or screen recording "
            "in one continuous smooth camera motion."
        ),
        params=ScreenFocusParams(
            preset_id="three_step_tour",
            waypoints=[
                FocusWaypoint(x=0.18, y=0.45, zoom=1.6, hold_sec=0.25),
                FocusWaypoint(x=0.52, y=0.26, zoom=1.6, hold_sec=0.25),
                FocusWaypoint(x=0.80, y=0.65, zoom=1.6, hold_sec=0.30),
            ],
            zoom_in_sec=0.45,
            pan_sec=2.00,
            zoom_out_sec=0.45,
            emphasis_mode="spotlight_dim",
            dim_opacity=0.58,
            focus_box_width=0.30,
            focus_box_height=0.20,
            sfx_preset="subtle_click_glide",
        ),
    ),
]

SCREEN_FOCUS_SFX_PRESETS: list[ScreenFocusSfxPresetInfo] = [
    ScreenFocusSfxPresetInfo(
        id="soft_whoosh",
        name="Soft Air Whoosh",
        tagline="Silky low-mid air swoosh synced to zoom & pan",
        preview_url="/api/screen-focus/sfx-preview/soft_whoosh",
    ),
    ScreenFocusSfxPresetInfo(
        id="crisp_ui_whoosh",
        name="Crisp macOS UI Whoosh",
        tagline="Clean modern Apple-style airy sweep",
        preview_url="/api/screen-focus/sfx-preview/crisp_ui_whoosh",
    ),
    ScreenFocusSfxPresetInfo(
        id="cinematic_glide",
        name="Deep Cinematic Glide",
        tagline="Warm sub-bass + smooth filtered air swell",
        preview_url="/api/screen-focus/sfx-preview/cinematic_glide",
    ),
    ScreenFocusSfxPresetInfo(
        id="subtle_click_glide",
        name="Subtle UI Pop + Glide",
        tagline="Gentle focus pop followed by soft pan glide",
        preview_url="/api/screen-focus/sfx-preview/subtle_click_glide",
    ),
    ScreenFocusSfxPresetInfo(
        id="none",
        name="No SFX (Silent)",
        tagline="Animation only, no audio clips added",
        preview_url=None,
    ),
]


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


def _compute_camera_center_for_focus(fx: float, fy: float, zoom: float) -> tuple[float, float]:
    """Compute Fusion Transform.Center so that focus point (fx, fy) in Fusion coords lands in frame center.

    In Fusion Transform (with Pivot at {0.5, 0.5}):
    Moving Center to (0.5 + (0.5 - fx) * zoom, 0.5 + (0.5 - fy) * zoom) brings (fx, fy) to screen center,
    clamped safely so edges never reveal black bars when zoomed in.
    """
    z = max(1.0, float(zoom))
    cx = 0.5 + (0.5 - fx) * z
    cy = 0.5 + (0.5 - fy) * z
    # Prevent out-of-frame black edges: max allowed shift is (z - 1) / 2
    max_shift = max(0.0, (z - 1.0) * 0.5)
    cx = _clamp(cx, 0.5 - max_shift, 0.5 + max_shift)
    cy = _clamp(cy, 0.5 - max_shift, 0.5 + max_shift)
    return round(cx, 5), round(cy, 5)


def _resolve_waypoint_emphasis_and_box(
    wp: FocusWaypoint,
    params: ScreenFocusParams,
    timeline_width: int,
    timeline_height: int,
) -> tuple[float, float, float, float, float]:
    """Resolve effective (width, height, corner_radius, spotlight_alpha, highlight_alpha) for a waypoint.

    Applies timeline aspect-ratio correction for 'square' and 'circle' shapes so they render as true
    1:1 squares or perfect circles in DaVinci Fusion's normalized RectangleMask coordinates.
    """
    mode = wp.emphasis_mode or params.emphasis_mode
    shape = wp.box_shape or "rect"
    raw_w = wp.box_width if wp.box_width is not None else params.focus_box_width
    raw_h = wp.box_height if wp.box_height is not None else params.focus_box_height
    aspect = float(max(1, timeline_width)) / float(max(1, timeline_height))

    if shape in ("square", "circle"):
        if aspect >= 1.0:
            eff_h = _clamp(raw_h, 0.05, 0.95)
            eff_w = _clamp(eff_h / aspect, 0.05, 0.95)
        else:
            eff_w = _clamp(raw_w, 0.05, 0.95)
            eff_h = _clamp(eff_w * aspect, 0.05, 0.95)
    else:
        eff_w = _clamp(raw_w, 0.05, 0.95)
        eff_h = _clamp(raw_h, 0.05, 0.95)

    if shape == "circle":
        eff_cr = 1.0
    else:
        raw_cr = wp.box_corner_radius if wp.box_corner_radius is not None else params.focus_box_corner_radius
        eff_cr = _clamp(raw_cr, 0.0, 1.0)

    spot_val = _clamp(params.dim_opacity, 0.05, 0.95) if mode == "spotlight_dim" else 0.0
    hl_val = _clamp(params.highlight_opacity, 0.1, 1.0) if mode == "highlight_box" else 0.0
    return round(eff_w, 5), round(eff_h, 5), round(eff_cr, 5), round(spot_val, 5), round(hl_val, 5)


def build_screen_focus_keyframes(
    params: ScreenFocusParams,
    clip_duration_sec: float,
    fps: float = 24.0,
    timeline_width: int = 1920,
    timeline_height: int = 1080,
) -> dict[str, Any]:
    """Build frame-offset keyframes for Zoom, Center, Focus Box geometry (W/H/CornerRadius), and Emphasis.

    Timeline structure (all frame offsets relative to clip/segment start frame 0):
      [0]                    -> 1.0x unzoomed, center (0.5, 0.5), emphasis 0
      [t_in]                 -> waypoint[0] (zoomed in, focused on start point)
      [t_in + hold_0]        -> hold at waypoint[0]
      ... smooth pan & shape/emphasis morph across waypoints[1..N-1] with optional holds ...
      [t_out_start]          -> last waypoint hold end
      [total_frames]         -> 1.0x unzoomed, center (0.5, 0.5), emphasis 0
    """
    safe_fps = max(12.0, float(fps))
    total_sec = max(0.5, float(clip_duration_sec))
    waypoints = params.waypoints if params.waypoints else [FocusWaypoint()]

    # Compute raw phase durations and scale proportionally if they exceed clip duration
    total_hold = sum(max(0.0, w.hold_sec) for w in waypoints)
    raw_pan = max(0.0, params.pan_sec) if len(waypoints) > 1 else 0.0
    raw_total = max(0.1, params.zoom_in_sec) + total_hold + raw_pan + max(0.1, params.zoom_out_sec)

    scale = 1.0
    if raw_total > total_sec * 0.98:
        scale = (total_sec * 0.98) / raw_total

    t_zoom_in = max(0.08, params.zoom_in_sec * scale)
    t_zoom_out = max(0.08, params.zoom_out_sec * scale)
    t_pan_total = raw_pan * scale
    holds = [max(0.0, w.hold_sec * scale) for w in waypoints]

    # Distribute any remaining slack evenly into holds so animation spans the full marked segment cleanly
    used = t_zoom_in + t_zoom_out + t_pan_total + sum(holds)
    slack = max(0.0, total_sec - used)
    if slack > 0.02:
        extra_per_wp = slack / len(waypoints)
        holds = [h + extra_per_wp for h in holds]

    def to_frame(sec: float) -> int:
        return max(0, int(round(sec * safe_fps)))

    end_frame = max(4, to_frame(total_sec))

    first_wp = waypoints[0]
    first_fx = _clamp(first_wp.x, 0.02, 0.98)
    first_fy = _clamp(1.0 - first_wp.y, 0.02, 0.98)
    first_w, first_h, first_cr, _, _ = _resolve_waypoint_emphasis_and_box(
        first_wp, params, timeline_width, timeline_height
    )

    size_kfs: list[dict[str, Any]] = []
    center_kfs: list[dict[str, Any]] = []
    focus_kfs: list[dict[str, Any]] = []
    width_kfs: list[dict[str, Any]] = []
    height_kfs: list[dict[str, Any]] = []
    cr_kfs: list[dict[str, Any]] = []
    spotlight_kfs: list[dict[str, Any]] = []
    highlight_kfs: list[dict[str, Any]] = []
    emphasis_kfs: list[dict[str, Any]] = []

    def push_kf(
        frame: int,
        fx: float,
        fy: float,
        zoom: float,
        box_w: float,
        box_h: float,
        box_cr: float,
        spot_val: float,
        hl_val: float,
        unzoomed: bool = False,
    ) -> None:
        if unzoomed:
            cx, cy = 0.5, 0.5
        else:
            cx, cy = _compute_camera_center_for_focus(fx, fy, zoom)
        # Avoid duplicate frame numbers (keep strictly increasing)
        if size_kfs and frame <= size_kfs[-1]["frame"]:
            frame = size_kfs[-1]["frame"] + 1
        size_kfs.append({"frame": frame, "value": round(zoom, 5)})
        center_kfs.append({"frame": frame, "x": cx, "y": cy})
        focus_kfs.append({"frame": frame, "x": round(fx, 5), "y": round(fy, 5)})
        width_kfs.append({"frame": frame, "value": round(box_w, 5)})
        height_kfs.append({"frame": frame, "value": round(box_h, 5)})
        cr_kfs.append({"frame": frame, "value": round(box_cr, 5)})
        spotlight_kfs.append({"frame": frame, "value": round(spot_val, 5)})
        highlight_kfs.append({"frame": frame, "value": round(hl_val, 5)})
        emphasis_kfs.append({"frame": frame, "value": round(max(spot_val, hl_val), 5)})

    # Frame 0: Start unzoomed, emphasis 0, seeded with first waypoint's box geometry
    push_kf(0, first_fx, first_fy, 1.0, first_w, first_h, first_cr, 0.0, 0.0, unzoomed=True)

    if params.timing_mode == "timestamp_pinned":
        # Timestamp-pinned mode: each waypoint lands at its exact time_sec along the marked segment
        n_wp = len(waypoints)
        timed_wps: list[tuple[float, FocusWaypoint]] = []
        for idx, wp in enumerate(waypoints):
            if wp.time_sec is not None:
                t_val = _clamp(wp.time_sec, 0.05, max(0.06, total_sec - 0.05))
            else:
                frac = (idx + 1) / float(n_wp + 1)
                t_val = _clamp(total_sec * frac, 0.05, max(0.06, total_sec - 0.05))
            timed_wps.append((t_val, wp))
        timed_wps.sort(key=lambda pair: pair[0])

        first_t, first_timed_wp = timed_wps[0]
        first_fx = _clamp(first_timed_wp.x, 0.02, 0.98)
        first_fy = _clamp(1.0 - first_timed_wp.y, 0.02, 0.98)
        first_w, first_h, first_cr, _, _ = _resolve_waypoint_emphasis_and_box(
            first_timed_wp, params, timeline_width, timeline_height
        )
        # Re-seed frame 0 with the sorted first waypoint's box geometry
        focus_kfs[0] = {"frame": 0, "x": round(first_fx, 5), "y": round(first_fy, 5)}
        width_kfs[0] = {"frame": 0, "value": round(first_w, 5)}
        height_kfs[0] = {"frame": 0, "value": round(first_h, 5)}
        cr_kfs[0] = {"frame": 0, "value": round(first_cr, 5)}

        zoom_in_dur = max(0.08, min(params.zoom_in_sec, first_t))
        zoom_in_start_sec = max(0.0, first_t - zoom_in_dur)
        if zoom_in_start_sec > 0.04:
            push_kf(
                to_frame(zoom_in_start_sec),
                first_fx,
                first_fy,
                1.0,
                first_w,
                first_h,
                first_cr,
                0.0,
                0.0,
                unzoomed=True,
            )

        pan_start_sec = first_t
        last_hold_end_sec = first_t

        for i, (wp_t, wp) in enumerate(timed_wps):
            fx = _clamp(wp.x, 0.02, 0.98)
            fy = _clamp(1.0 - wp.y, 0.02, 0.98)
            z = _clamp(wp.zoom, 1.0, 5.0)
            bw, bh, bcr, sv, hv = _resolve_waypoint_emphasis_and_box(
                wp, params, timeline_width, timeline_height
            )
            arrive_f = to_frame(wp_t)
            push_kf(arrive_f, fx, fy, z, bw, bh, bcr, sv, hv)

            # Clamp hold so it does not collide with the next waypoint or clip end
            if i < len(timed_wps) - 1:
                next_t = timed_wps[i + 1][0]
                max_hold = max(0.0, next_t - wp_t - 0.12)
            else:
                max_hold = max(0.0, total_sec - wp_t - 0.08)
            eff_hold = min(max(0.0, wp.hold_sec), max_hold)
            hold_end_sec = wp_t + eff_hold
            if i == 0:
                pan_start_sec = hold_end_sec
            last_hold_end_sec = hold_end_sec

            if eff_hold > 0.04:
                hold_f = to_frame(hold_end_sec)
                if hold_f > arrive_f:
                    push_kf(hold_f, fx, fy, z, bw, bh, bcr, sv, hv)

        last_t, last_wp = timed_wps[-1]
        last_fx = _clamp(last_wp.x, 0.02, 0.98)
        last_fy = _clamp(1.0 - last_wp.y, 0.02, 0.98)
        last_w, last_h, last_cr, _, _ = _resolve_waypoint_emphasis_and_box(
            last_wp, params, timeline_width, timeline_height
        )
        zoom_out_dur = max(0.08, min(params.zoom_out_sec, max(0.08, total_sec - last_hold_end_sec)))
        zoom_out_end_sec = min(total_sec, last_hold_end_sec + zoom_out_dur)
        out_f = to_frame(zoom_out_end_sec)
        push_kf(out_f, last_fx, last_fy, 1.0, last_w, last_h, last_cr, 0.0, 0.0, unzoomed=True)

        if end_frame > size_kfs[-1]["frame"]:
            push_kf(end_frame, last_fx, last_fy, 1.0, last_w, last_h, last_cr, 0.0, 0.0, unzoomed=True)

        final_frame = size_kfs[-1]["frame"]
        pan_span = max(0.0, last_t - pan_start_sec) if len(timed_wps) > 1 else 0.0
        return {
            "total_frames": final_frame,
            "zoom_in_start_sec": round(zoom_in_start_sec, 4),
            "zoom_in_sec": round(zoom_in_dur, 4),
            "pan_start_sec": round(pan_start_sec, 4),
            "pan_sec": round(pan_span, 4),
            "zoom_out_start_sec": round(last_hold_end_sec, 4),
            "zoom_out_sec": round(zoom_out_dur, 4),
            "size_keyframes": size_kfs,
            "center_keyframes": center_kfs,
            "focus_keyframes": focus_kfs,
            "width_keyframes": width_kfs,
            "height_keyframes": height_kfs,
            "corner_radius_keyframes": cr_kfs,
            "spotlight_keyframes": spotlight_kfs,
            "highlight_keyframes": highlight_kfs,
            "emphasis_keyframes": emphasis_kfs,
        }

    # Auto-paced mode: visit every waypoint with even pan distribution
    cursor_sec = t_zoom_in
    seg_pan_sec = t_pan_total / max(1, len(waypoints) - 1) if len(waypoints) > 1 else 0.0
    pan_start_sec = cursor_sec + holds[0]

    for i, wp in enumerate(waypoints):
        fx = _clamp(wp.x, 0.02, 0.98)
        fy = _clamp(1.0 - wp.y, 0.02, 0.98)
        z = _clamp(wp.zoom, 1.0, 5.0)
        bw, bh, bcr, sv, hv = _resolve_waypoint_emphasis_and_box(
            wp, params, timeline_width, timeline_height
        )
        arrive_f = to_frame(cursor_sec)
        push_kf(arrive_f, fx, fy, z, bw, bh, bcr, sv, hv)

        if holds[i] > 0.04:
            cursor_sec += holds[i]
            hold_f = to_frame(cursor_sec)
            if hold_f > arrive_f:
                push_kf(hold_f, fx, fy, z, bw, bh, bcr, sv, hv)

        if i < len(waypoints) - 1:
            cursor_sec += seg_pan_sec

    # Final Zoom Out back to 1.0x
    last_wp = waypoints[-1]
    last_fx = _clamp(last_wp.x, 0.02, 0.98)
    last_fy = _clamp(1.0 - last_wp.y, 0.02, 0.98)
    last_w, last_h, last_cr, _, _ = _resolve_waypoint_emphasis_and_box(
        last_wp, params, timeline_width, timeline_height
    )
    out_frame = max(end_frame, size_kfs[-1]["frame"] + max(2, to_frame(t_zoom_out)))
    push_kf(out_frame, last_fx, last_fy, 1.0, last_w, last_h, last_cr, 0.0, 0.0, unzoomed=True)

    return {
        "total_frames": out_frame,
        "zoom_in_start_sec": 0.0,
        "zoom_in_sec": round(t_zoom_in, 4),
        "pan_start_sec": round(pan_start_sec, 4),
        "pan_sec": round(t_pan_total, 4),
        "zoom_out_start_sec": round(max(0.0, total_sec - t_zoom_out), 4),
        "zoom_out_sec": round(t_zoom_out, 4),
        "size_keyframes": size_kfs,
        "center_keyframes": center_kfs,
        "focus_keyframes": focus_kfs,
        "width_keyframes": width_kfs,
        "height_keyframes": height_kfs,
        "corner_radius_keyframes": cr_kfs,
        "spotlight_keyframes": spotlight_kfs,
        "highlight_keyframes": highlight_kfs,
        "emphasis_keyframes": emphasis_kfs,
    }


def _synthesize_whoosh_wav(
    out_path: Path,
    *,
    preset_id: str,
    phase: str,  # "zoom_in" | "pan" | "zoom_out"
    duration_sec: float,
    volume_db: float,
) -> Path:
    """Synthesize a crisp, studio-smooth 48kHz stereo whoosh/UI SFX WAV using numpy (zero external deps)."""
    sr = 48000
    dur = _clamp(duration_sec, 0.22, 1.8)
    n = int(sr * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)
    u = t / max(dur, 1e-6)  # 0..1

    # Deterministic seeded noise for consistent silky air texture
    seed_map = {"soft_whoosh": 101, "crisp_ui_whoosh": 202, "cinematic_glide": 303, "subtle_click_glide": 404}
    rng = np.random.default_rng(seed_map.get(preset_id, 101) + (1 if phase == "zoom_in" else 2 if phase == "pan" else 3))
    white = rng.standard_normal(n)

    # Smooth moving-average lowpass for warm air (no harsh hiss)
    def lowpass(sig: np.ndarray, win: int) -> np.ndarray:
        k = np.ones(max(1, win), dtype=np.float64) / max(1, win)
        return np.convolve(sig, k, mode="same")

    # Pitch & envelope shape per phase
    if phase == "zoom_in":
        env = np.sin(np.pi * (u ** 0.75)) ** 1.6
        f0, f1 = (160.0, 520.0) if preset_id != "cinematic_glide" else (85.0, 260.0)
        pan_l = np.linspace(0.88, 1.0, n)
        pan_r = np.linspace(1.0, 0.88, n)
    elif phase == "pan":
        env = np.sin(np.pi * u) ** 1.8 * 0.72
        f0, f1 = (240.0, 360.0) if preset_id != "cinematic_glide" else (110.0, 180.0)
        # Gentle stereo left-to-right sweep!
        pan_l = np.linspace(1.0, 0.62, n)
        pan_r = np.linspace(0.62, 1.0, n)
    else:  # zoom_out
        env = np.sin(np.pi * (u ** 1.15)) ** 1.6
        f0, f1 = (460.0, 140.0) if preset_id != "cinematic_glide" else (240.0, 75.0)
        pan_l = np.linspace(1.0, 0.88, n)
        pan_r = np.linspace(0.88, 1.0, n)

    # Smooth swept resonant tone + filtered air noise
    inst_freq = f0 + (f1 - f0) * (0.5 - 0.5 * np.cos(np.pi * u))
    phase_rad = 2.0 * np.pi * np.cumsum(inst_freq) / sr
    tone = np.sin(phase_rad)

    if preset_id == "crisp_ui_whoosh":
        air = lowpass(white, 14) - lowpass(white, 70)
        raw = (0.38 * tone + 0.62 * air * 2.2) * env
    elif preset_id == "cinematic_glide":
        sub = np.sin(0.5 * phase_rad)
        air = lowpass(white, 36) - lowpass(white, 140)
        raw = (0.45 * sub + 0.25 * tone + 0.45 * air * 2.5) * env
    elif preset_id == "subtle_click_glide":
        air = lowpass(white, 20) - lowpass(white, 90)
        # Soft UI tactile pop at attack for zoom_in / zoom_out
        pop = np.zeros(n, dtype=np.float64)
        if phase in ("zoom_in", "zoom_out"):
            pop_len = min(n, int(0.035 * sr))
            tp = t[:pop_len]
            pop[:pop_len] = np.sin(2.0 * np.pi * (950.0 if phase == "zoom_in" else 680.0) * tp) * np.exp(-tp * 95.0) * 0.45
        raw = (0.28 * tone + 0.55 * air * 2.0) * env + pop
    else:  # soft_whoosh
        air = lowpass(white, 24) - lowpass(white, 110)
        raw = (0.30 * tone + 0.70 * air * 2.4) * env

    # Normalize & apply volume_db gain
    peak = float(np.max(np.abs(raw))) if n > 0 else 1.0
    if peak > 1e-6:
        raw = raw / peak
    gain = 10.0 ** (_clamp(volume_db, -30.0, 6.0) / 20.0) * 0.78
    raw = np.clip(raw * gain, -0.98, 0.98)

    left = np.clip(raw * pan_l, -0.98, 0.98)
    right = np.clip(raw * pan_r, -0.98, 0.98)

    # Interleave 16-bit PCM stereo
    stereo = np.empty(n * 2, dtype=np.int16)
    stereo[0::2] = (left * 32767.0).astype(np.int16)
    stereo[1::2] = (right * 32767.0).astype(np.int16)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return out_path


def ensure_screen_focus_sfx_files(
    sfx_dir: Path,
    *,
    preset_id: str,
    zoom_in_sec: float,
    pan_sec: float,
    zoom_out_sec: float,
    total_duration_sec: float,
    volume_db: float = -6.0,
    muted: bool = False,
    zoom_in_start_sec: float | None = None,
    pan_start_sec: float | None = None,
    zoom_out_start_sec: float | None = None,
) -> list[dict[str, Any]]:
    """Generate/reuse synced 48kHz stereo SFX WAV files and return timeline cue dicts."""
    if muted or preset_id == "none":
        return []

    sfx_dir.mkdir(parents=True, exist_ok=True)
    vol_tag = f"{int(round(volume_db))}db".replace("-", "m")

    cues: list[dict[str, Any]] = []
    # 1. Zoom In SFX synced to actual zoom-in start timestamp
    in_dur = _clamp(zoom_in_sec, 0.28, 0.95)
    in_offset = (
        _clamp(zoom_in_start_sec, 0.0, max(0.0, total_duration_sec - in_dur))
        if zoom_in_start_sec is not None
        else 0.0
    )
    in_path = sfx_dir / f"sf_{preset_id}_zoom_in_{vol_tag}.wav"
    _synthesize_whoosh_wav(in_path, preset_id=preset_id, phase="zoom_in", duration_sec=in_dur, volume_db=volume_db)
    cues.append(
        {
            "phase": "zoom_in",
            "offset_sec": round(in_offset, 4),
            "duration_sec": round(in_dur, 4),
            "file_path": str(in_path),
            "volume_db": float(volume_db),
        }
    )

    # 2. Pan Glide SFX synced right when pan starts
    if pan_sec >= 0.25:
        pan_dur = _clamp(min(pan_sec, 1.1), 0.30, 1.1)
        pan_offset = (
            _clamp(pan_start_sec, 0.0, max(0.0, total_duration_sec - pan_dur))
            if pan_start_sec is not None
            else max(0.15, zoom_in_sec * 0.95)
        )
        pan_path = sfx_dir / f"sf_{preset_id}_pan_{vol_tag}.wav"
        _synthesize_whoosh_wav(pan_path, preset_id=preset_id, phase="pan", duration_sec=pan_dur, volume_db=volume_db - 2.0)
        cues.append(
            {
                "phase": "pan",
                "offset_sec": round(pan_offset, 4),
                "duration_sec": round(pan_dur, 4),
                "file_path": str(pan_path),
                "volume_db": float(volume_db - 2.0),
            }
        )

    # 3. Zoom Out SFX synced to actual zoom-out start timestamp
    out_dur = _clamp(zoom_out_sec, 0.28, 0.95)
    out_offset = (
        _clamp(zoom_out_start_sec, 0.0, max(0.0, total_duration_sec - out_dur))
        if zoom_out_start_sec is not None
        else max(0.2, total_duration_sec - out_dur)
    )
    out_path = sfx_dir / f"sf_{preset_id}_zoom_out_{vol_tag}.wav"
    _synthesize_whoosh_wav(out_path, preset_id=preset_id, phase="zoom_out", duration_sec=out_dur, volume_db=volume_db)
    cues.append(
        {
            "phase": "zoom_out",
            "offset_sec": round(out_offset, 4),
            "duration_sec": round(out_dur, 4),
            "file_path": str(out_path),
            "volume_db": float(volume_db),
        }
    )

    return cues


def build_screen_focus_lua_payload(
    params: ScreenFocusParams,
    *,
    clip_duration_sec: float,
    fps: float,
    timeline_width: int,
    timeline_height: int,
) -> dict[str, Any]:
    """Build the complete Fusion + emphasis payload for SilenceCut.lua."""
    plan = build_screen_focus_keyframes(
        params,
        clip_duration_sec=clip_duration_sec,
        fps=fps,
        timeline_width=timeline_width,
        timeline_height=timeline_height,
    )
    r, g, b = hex_to_rgb_floats(params.highlight_color)
    ref_dim = max(320, min(timeline_width, timeline_height))
    border_norm = _clamp(params.highlight_border_px / float(ref_dim), 0.0008, 0.04)
    has_spotlight = any(k["value"] > 0.001 for k in plan.get("spotlight_keyframes", []))
    has_highlight = any(k["value"] > 0.001 for k in plan.get("highlight_keyframes", []))

    return {
        "emphasisMode": params.emphasis_mode,
        "hasSpotlight": has_spotlight,
        "hasHighlight": has_highlight,
        "dimOpacity": round(_clamp(params.dim_opacity, 0.05, 0.95), 4),
        "focusBoxWidth": round(_clamp(params.focus_box_width, 0.05, 0.95), 4),
        "focusBoxHeight": round(_clamp(params.focus_box_height, 0.05, 0.95), 4),
        "focusBoxCornerRadius": round(_clamp(params.focus_box_corner_radius, 0.0, 1.0), 4),
        "highlightRGB": [round(r, 4), round(g, 4), round(b, 4)],
        "highlightBorderWidth": round(border_norm, 6),
        "highlightOpacity": round(_clamp(params.highlight_opacity, 0.1, 1.0), 4),
        "easing": params.easing,
        "keyframes": plan,
    }
