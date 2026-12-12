"""Native Fusion keyframe curve builder & zero-silence SFX sync engine for Image Animation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from app.core.image_anim_schemas import (
    ImageAnimDirection,
    ImageAnimParams,
    ImageAnimPresetId,
    ImageAnimPresetInfo,
)
from app.core.sfx_schemas import SfxAsset

IMAGE_ANIM_PRESETS: list[ImageAnimPresetInfo] = [
    ImageAnimPresetInfo(
        id="pop_up",
        name="Pop Up (Overshoot)",
        short_desc="Snappy 0% → 113% → 100% elastic pop, then locks static.",
        best_for="Logos, icons, badges, $20 callouts",
        default_duration_sec=0.26,
        supports_direction=False,
        default_direction="bottom",
        default_motion_blur=False,
        recommended_sfx_categories=["pop", "click", "ui"],
        preferred_sfx_keywords=["pop_up", "hard_pop", "pop_1", "pop"],
        badge="Most Popular",
    ),
    ImageAnimPresetInfo(
        id="slide_up_pop",
        name="Fast Slide-Up Pop",
        short_desc="Shoots in fast from bottom/edge with tiny overshoot & motion blur.",
        best_for="Lower-third cards, price tags, app screenshots",
        default_duration_sec=0.28,
        supports_direction=True,
        default_direction="bottom",
        default_motion_blur=True,
        recommended_sfx_categories=["whoosh", "pop"],
        preferred_sfx_keywords=["short_transition", "whoosh", "swoosh"],
        badge="Creator Classic",
    ),
    ImageAnimPresetInfo(
        id="ball_drop",
        name="Ball Drop & Bounce",
        short_desc="Gravity drop → floor impact squash/stretch → 2 diminishing bounces.",
        best_for="App icons (Claude, ChatGPT), coins, stickers",
        default_duration_sec=0.55,
        supports_direction=False,
        default_direction="top",
        default_motion_blur=True,
        recommended_sfx_categories=["hit", "pop"],
        preferred_sfx_keywords=["thud", "punch", "heavy_object", "impact", "drop"],
        badge="Physics Bounce",
    ),
    ImageAnimPresetInfo(
        id="slam_impact",
        name="Slam / Stamp Impact",
        short_desc="Oversized 185% slams down to 100% with 2-frame camera shake.",
        best_for="Big numbers ($20, 10x), warnings, stamps",
        default_duration_sec=0.28,
        supports_direction=False,
        default_direction="top",
        default_motion_blur=True,
        recommended_sfx_categories=["hit", "ui"],
        preferred_sfx_keywords=["boom", "punch", "impact", "kaching"],
        badge="High Impact",
    ),
    ImageAnimPresetInfo(
        id="elastic_whip",
        name="Elastic Whip-In",
        short_desc="High-velocity directional whip with tilt & elastic recoil settle.",
        best_for="Side comparisons, tool logos, feature cards",
        default_duration_sec=0.34,
        supports_direction=True,
        default_direction="left",
        default_motion_blur=True,
        recommended_sfx_categories=["whoosh"],
        preferred_sfx_keywords=["clean_fast_swoosh", "arrow_whoosh", "swoosh", "whoosh"],
        badge="Directional",
    ),
    ImageAnimPresetInfo(
        id="icon_tilt_pop",
        name="Icon Tilt-Pop",
        short_desc="Pops in while twisting -18° → +5° → 0° for playful energy.",
        best_for="Brand icons, emojis, thumbs-up, badges",
        default_duration_sec=0.30,
        supports_direction=False,
        default_direction="bottom",
        default_motion_blur=False,
        recommended_sfx_categories=["pop", "ui"],
        preferred_sfx_keywords=["bloop", "suction_pop", "cartoon", "pop"],
        badge="Playful",
    ),
    ImageAnimPresetInfo(
        id="cash_ping",
        name="Cash / Notification Ping",
        short_desc="Crisp micro-pop with subtle upward float settle.",
        best_for="$20 pricing, revenue numbers, notification popups",
        default_duration_sec=0.32,
        supports_direction=False,
        default_direction="bottom",
        default_motion_blur=False,
        recommended_sfx_categories=["ui", "pop", "click"],
        preferred_sfx_keywords=["cash_ting", "kaching", "money", "notification", "ping"],
        badge="Finance / UI",
    ),
    ImageAnimPresetInfo(
        id="zoom_out_settle",
        name="Smooth Zoom-Out Settle",
        short_desc="Clean editorial 128% → 100% settle with quick fade-in.",
        best_for="Clean explainers, charts, screenshots, quotes",
        default_duration_sec=0.32,
        supports_direction=False,
        default_direction="bottom",
        default_motion_blur=False,
        recommended_sfx_categories=["pop", "click", "whoosh"],
        preferred_sfx_keywords=["pop_1", "soft", "click", "pop"],
        badge="Editorial",
    ),
    ImageAnimPresetInfo(
        id="tech_glitch",
        name="Tech Glitch Snap",
        short_desc="3-frame rapid flicker + micro horizontal jitter → locks static.",
        best_for="AI/code graphics, terminal clips, tech icons",
        default_duration_sec=0.24,
        supports_direction=False,
        default_direction="left",
        default_motion_blur=False,
        recommended_sfx_categories=["ui", "click", "hit"],
        preferred_sfx_keywords=["glitch", "tech", "mouse_click", "click"],
        badge="Tech / AI",
    ),
]

PRESET_BY_ID: dict[ImageAnimPresetId, ImageAnimPresetInfo] = {
    p.id: p for p in IMAGE_ANIM_PRESETS
}


def _direction_vector(direction: ImageAnimDirection) -> tuple[float, float]:
    """Return Fusion (dx, dy) starting offset direction (Fusion Y is 0=bottom, 1=top)."""
    if direction == "bottom":
        return (0.0, -1.0)
    if direction == "top":
        return (0.0, 1.0)
    if direction == "left":
        return (-1.0, 0.0)
    return (1.0, 0.0)  # right


def _norm_to_frame(t_norm: float, total_frames: int) -> int:
    return max(0, min(total_frames, int(round(t_norm * total_frames))))


def _dedup_keyframes(kfs: list[tuple[int, float]]) -> list[list[float]]:
    """Keep strictly increasing frame indices (last value wins on collision) for Fusion BezierSpline."""
    by_frame: dict[int, float] = {}
    for frame, val in kfs:
        by_frame[int(frame)] = round(float(val), 5)
    return [[float(f), by_frame[f]] for f in sorted(by_frame.keys())]


def build_animation_keyframes(
    params: ImageAnimParams,
    fps: float,
    clip_duration_frames: int,
    zoom_x: float = 1.0,
    zoom_y: float = 1.0,
) -> dict[str, Any]:
    """Build native Fusion Transform + BrightnessContrast keyframe payload.

    All resting states land strictly at:
      Size = 1.0 (or XSize=1.0, YSize=1.0), Center = {0.5, 0.5}, Angle = 0.0, Gain = 1.0
    so the user's Edit-page Position (Pan/Tilt) and Zoom (ZoomX/ZoomY) are 100% preserved.
    """
    safe_fps = max(12.0, min(120.0, float(fps or 24.0)))
    safe_clip_frames = max(6, int(clip_duration_frames or round(safe_fps * 2.0)))

    # Clamp intro duration so it always fits inside the clip cleanly
    requested_intro_frames = max(3, int(round(params.duration_sec * safe_fps)))
    intro_frames = min(requested_intro_frames, max(3, safe_clip_frames - 2))
    effective_intro_sec = intro_frames / safe_fps

    # Inverse scale for travel offsets so small icons (e.g. ZoomY=0.25) still travel crisply on screen
    inv_x = min(3.2, 1.0 / max(0.30, min(1.5, abs(float(zoom_x or 1.0)))))
    inv_y = min(3.2, 1.0 / max(0.30, min(1.5, abs(float(zoom_y or 1.0)))))

    use_size_and_aspect = True
    size_kf: list[tuple[int, float]] = []
    x_size_kf: list[tuple[int, float]] = []
    y_size_kf: list[tuple[int, float]] = []
    cx_kf: list[tuple[int, float]] = []
    cy_kf: list[tuple[int, float]] = []
    angle_kf: list[tuple[int, float]] = []
    opacity_kf: list[tuple[int, float]] = []

    impact_offset_ms = 0
    preset = params.preset_id

    def f(t: float) -> int:
        return _norm_to_frame(t, intro_frames)

    if preset == "pop_up":
        size_kf = [
            (f(0.00), 0.0),
            (f(0.56), 1.13),
            (f(0.80), 0.97),
            (f(1.00), 1.0),
        ]
        impact_offset_ms = 0

    elif preset == "slide_up_pop":
        vx, vy = _direction_vector(params.direction)
        dist_x = 0.34 * inv_x
        dist_y = 0.34 * inv_y
        over_x = -0.032 * inv_x
        over_y = -0.032 * inv_y
        cx_kf = [
            (f(0.00), 0.5 + vx * dist_x),
            (f(0.68), 0.5 + vx * over_x),
            (f(1.00), 0.5),
        ]
        cy_kf = [
            (f(0.00), 0.5 + vy * dist_y),
            (f(0.68), 0.5 + vy * over_y),
            (f(1.00), 0.5),
        ]
        size_kf = [
            (f(0.00), 0.72),
            (f(0.66), 1.06),
            (f(1.00), 1.0),
        ]
        opacity_kf = [
            (f(0.00), 0.0),
            (f(0.22), 1.0),
        ]
        impact_offset_ms = int(round(effective_intro_sec * 0.45 * 1000.0))

    elif preset == "ball_drop":
        use_size_and_aspect = False
        drop_h = 0.48 * inv_y
        # Gravity drop -> Floor impact squash (t=0.34) -> Bounce 1 -> Squash 2 -> Bounce 2 -> Rest
        cy_kf = [
            (f(0.00), 0.5 + drop_h),
            (f(0.34), 0.5),
            (f(0.56), 0.5 + drop_h * 0.34),
            (f(0.73), 0.5),
            (f(0.85), 0.5 + drop_h * 0.11),
            (f(0.94), 0.5),
            (f(1.00), 0.5),
        ]
        x_size_kf = [
            (f(0.00), 0.92),
            (f(0.28), 0.90),
            (f(0.34), 1.18),
            (f(0.43), 0.95),
            (f(0.56), 1.00),
            (f(0.73), 1.09),
            (f(0.82), 0.98),
            (f(0.94), 1.03),
            (f(1.00), 1.00),
        ]
        y_size_kf = [
            (f(0.00), 1.08),
            (f(0.28), 1.12),
            (f(0.34), 0.80),
            (f(0.43), 1.06),
            (f(0.56), 1.00),
            (f(0.73), 0.90),
            (f(0.82), 1.02),
            (f(0.94), 0.97),
            (f(1.00), 1.00),
        ]
        opacity_kf = [
            (f(0.00), 0.0),
            (f(0.10), 1.0),
        ]
        # Sync floor-impact SFX directly to the first hit frame (t=0.34)!
        impact_offset_ms = int(round((f(0.34) / safe_fps) * 1000.0))

    elif preset == "slam_impact":
        size_kf = [
            (f(0.00), 1.85),
            (f(0.36), 0.94),
            (f(0.58), 1.03),
            (f(1.00), 1.00),
        ]
        opacity_kf = [
            (f(0.00), 0.0),
            (f(0.18), 1.0),
        ]
        shake_x = 0.014 * inv_x
        shake_y = 0.012 * inv_y
        cx_kf = [
            (f(0.00), 0.5),
            (f(0.36), 0.5),
            (f(0.48), 0.5 + shake_x),
            (f(0.62), 0.5 - shake_x * 0.75),
            (f(0.78), 0.5 + shake_x * 0.35),
            (f(1.00), 0.5),
        ]
        cy_kf = [
            (f(0.00), 0.5),
            (f(0.36), 0.5),
            (f(0.48), 0.5 - shake_y),
            (f(0.62), 0.5 + shake_y * 0.7),
            (f(0.78), 0.5 - shake_y * 0.3),
            (f(1.00), 0.5),
        ]
        angle_kf = [
            (f(0.00), 0.0),
            (f(0.36), -1.8),
            (f(0.55), 1.2),
            (f(0.78), -0.4),
            (f(1.00), 0.0),
        ]
        impact_offset_ms = int(round((f(0.36) / safe_fps) * 1000.0))

    elif preset == "elastic_whip":
        vx, vy = _direction_vector(params.direction)
        dist_x = 0.52 * inv_x
        dist_y = 0.48 * inv_y
        cx_kf = [
            (f(0.00), 0.5 + vx * dist_x),
            (f(0.55), 0.5 - vx * (0.065 * inv_x)),
            (f(0.78), 0.5 + vx * (0.022 * inv_x)),
            (f(1.00), 0.5),
        ]
        cy_kf = [
            (f(0.00), 0.5 + vy * dist_y),
            (f(0.55), 0.5 - vy * (0.055 * inv_y)),
            (f(0.78), 0.5 + vy * (0.018 * inv_y)),
            (f(1.00), 0.5),
        ]
        tilt_sign = -1.0 if vx >= 0 else 1.0
        angle_kf = [
            (f(0.00), tilt_sign * 9.0),
            (f(0.55), -tilt_sign * 3.0),
            (f(0.80), tilt_sign * 1.0),
            (f(1.00), 0.0),
        ]
        opacity_kf = [
            (f(0.00), 0.0),
            (f(0.16), 1.0),
        ]
        impact_offset_ms = int(round(effective_intro_sec * 0.38 * 1000.0))

    elif preset == "icon_tilt_pop":
        size_kf = [
            (f(0.00), 0.0),
            (f(0.56), 1.14),
            (f(0.80), 0.97),
            (f(1.00), 1.00),
        ]
        angle_kf = [
            (f(0.00), -18.0),
            (f(0.58), 5.0),
            (f(0.82), -1.5),
            (f(1.00), 0.0),
        ]
        impact_offset_ms = 0

    elif preset == "cash_ping":
        size_kf = [
            (f(0.00), 0.58),
            (f(0.42), 1.09),
            (f(0.74), 0.99),
            (f(1.00), 1.00),
        ]
        cy_kf = [
            (f(0.00), 0.5 - 0.10 * inv_y),
            (f(0.46), 0.5 + 0.02 * inv_y),
            (f(1.00), 0.5),
        ]
        opacity_kf = [
            (f(0.00), 0.0),
            (f(0.22), 1.0),
        ]
        impact_offset_ms = int(round(effective_intro_sec * 0.14 * 1000.0))

    elif preset == "zoom_out_settle":
        size_kf = [
            (f(0.00), 1.28),
            (f(0.65), 1.03),
            (f(1.00), 1.00),
        ]
        opacity_kf = [
            (f(0.00), 0.0),
            (f(0.45), 1.0),
        ]
        impact_offset_ms = 0

    elif preset == "tech_glitch":
        jit_x = 0.028 * inv_x
        cx_kf = [
            (f(0.00), 0.5 + jit_x),
            (f(0.22), 0.5 - jit_x * 0.85),
            (f(0.45), 0.5 + jit_x * 0.55),
            (f(0.68), 0.5 - jit_x * 0.30),
            (f(1.00), 0.5),
        ]
        size_kf = [
            (f(0.00), 0.93),
            (f(0.25), 1.04),
            (f(0.55), 0.98),
            (f(0.80), 1.02),
            (f(1.00), 1.00),
        ]
        opacity_kf = [
            (f(0.00), 0.0),
            (f(0.18), 1.0),
            (f(0.36), 0.18),
            (f(0.55), 1.0),
            (f(0.74), 0.38),
            (f(1.00), 1.0),
        ]
        impact_offset_ms = 0

    # Optional Exit Animation (appended cleanly at tail of clip if enough frames remain)
    exit_start_frame: int | None = None
    last_frame = max(intro_frames + 1, safe_clip_frames - 1)
    if params.exit_animation != "none":
        req_exit_frames = max(3, int(round(params.exit_duration_sec * safe_fps)))
        available_tail = last_frame - intro_frames
        if available_tail >= 5:
            exit_frames = min(req_exit_frames, available_tail - 1)
            exit_start_frame = last_frame - exit_frames
            if params.exit_animation == "pop_out":
                mid_exit = exit_start_frame + max(1, int(round(exit_frames * 0.35)))
                if use_size_and_aspect:
                    if not size_kf:
                        size_kf.append((0, 1.0))
                    size_kf.extend([
                        (exit_start_frame, 1.0),
                        (mid_exit, 1.09),
                        (last_frame, 0.0),
                    ])
                else:
                    x_size_kf.extend([
                        (exit_start_frame, 1.0),
                        (mid_exit, 1.09),
                        (last_frame, 0.0),
                    ])
                    y_size_kf.extend([
                        (exit_start_frame, 1.0),
                        (mid_exit, 1.09),
                        (last_frame, 0.0),
                    ])
            elif params.exit_animation == "slide_down":
                if not cy_kf:
                    cy_kf.append((0, 0.5))
                cy_kf.extend([
                    (exit_start_frame, 0.5),
                    (last_frame, 0.5 - 0.34 * inv_y),
                ])
                if not opacity_kf:
                    opacity_kf.append((0, 1.0))
                opacity_kf.extend([
                    (exit_start_frame, 1.0),
                    (last_frame, 0.0),
                ])

    return {
        "preset_id": preset,
        "fps": round(safe_fps, 4),
        "intro_frames": intro_frames,
        "effective_intro_sec": round(effective_intro_sec, 4),
        "clip_duration_frames": safe_clip_frames,
        "exit_start_frame": exit_start_frame,
        "impact_offset_ms": impact_offset_ms,
        "use_size_and_aspect": use_size_and_aspect,
        "motion_blur": bool(params.motion_blur),
        "keyframes": {
            "size": _dedup_keyframes(size_kf) if use_size_and_aspect and size_kf else [],
            "x_size": _dedup_keyframes(x_size_kf) if (not use_size_and_aspect) and x_size_kf else [],
            "y_size": _dedup_keyframes(y_size_kf) if (not use_size_and_aspect) and y_size_kf else [],
            "center_x": _dedup_keyframes(cx_kf) if cx_kf else [],
            "center_y": _dedup_keyframes(cy_kf) if cy_kf else [],
            "angle": _dedup_keyframes(angle_kf) if angle_kf else [],
            "opacity": _dedup_keyframes(opacity_kf) if opacity_kf else [],
        },
    }


def select_matching_sfx(
    preset_id: ImageAnimPresetId,
    catalog: list[SfxAsset],
    preferred_asset_id: str | None = None,
) -> SfxAsset | None:
    """Pick the best-matching trimmed SFX asset from the local library for a preset."""
    if not catalog:
        return None

    if preferred_asset_id:
        for asset in catalog:
            if asset.id == preferred_asset_id:
                return asset

    preset = PRESET_BY_ID[preset_id]
    cat_priority = {cat: idx for idx, cat in enumerate(preset.recommended_sfx_categories)}
    keywords = [kw.lower() for kw in preset.preferred_sfx_keywords]

    def _score(asset: SfxAsset) -> tuple[int, int, int, int]:
        # Higher score is better
        cat_rank = cat_priority.get(asset.category, 99)
        cat_score = (10 - cat_rank) * 100 if cat_rank < 99 else 0

        name_lower = asset.name.lower()
        kw_score = 0
        for idx, kw in enumerate(keywords):
            if kw in name_lower:
                kw_score = max(kw_score, (len(keywords) - idx) * 40)

        # Prefer crisp, snappy SFX (100ms - 950ms) over long ambient/cinematic tails
        dur = asset.duration_ms
        if 80 <= dur <= 900:
            dur_score = 30
        elif dur <= 1500:
            dur_score = 15
        else:
            dur_score = -20

        # Deterministic tie-breaker on shorter duration
        return (cat_score + kw_score + dur_score, kw_score, cat_score, -dur)

    ranked = sorted(catalog, key=_score, reverse=True)
    return ranked[0] if ranked else None


@dataclass(frozen=True)
class SfxPlacementPlan:
    """Exact timeline placement and trimmed duration for a synced SFX clip."""

    sfx_start_sec: float
    render_duration_ms: int
    sync_mode: str
    impact_offset_ms: int
    peak_offset_ms: int


def compute_sfx_placement(
    clip_tl_start_sec: float,
    clip_duration_sec: float,
    impact_offset_ms: int,
    animation_duration_sec: float,
    asset: SfxAsset,
) -> SfxPlacementPlan:
    """Compute frame-accurate, zero-silence SFX start time and non-trailing duration.

    - For `sync_mode == "peak"` (whooshes/sweeps): shifts start earlier by `peak_offset_ms`
      so the loudest apex lands on `clip_tl_start_sec + impact_offset_ms`.
    - For `sync_mode == "start"` (pops/hits/clicks/ui): aligns trimmed onset directly
      to `clip_tl_start_sec + impact_offset_ms` (e.g. Ball Drop floor impact frame).
    - Clamps duration so the SFX finishes cleanly right when the animation settles
      (+ at most 180 ms natural decay, never exceeding the clip's own duration).
    """
    target_beat_sec = max(0.0, float(clip_tl_start_sec) + (max(0, impact_offset_ms) / 1000.0))

    if asset.sync_mode == "peak" and asset.peak_offset_ms > 0:
        sfx_start_sec = max(0.0, target_beat_sec - (asset.peak_offset_ms / 1000.0))
    else:
        sfx_start_sec = target_beat_sec

    # Guarantee SFX finishes cleanly with the animation (no awkward lingering sound after static settle)
    safe_clip_dur = max(0.2, float(clip_duration_sec))
    anim_end_sec = float(clip_tl_start_sec) + min(safe_clip_dur, float(animation_duration_sec) + 0.18)
    allowed_dur_ms = int(round(max(140.0, (anim_end_sec - sfx_start_sec) * 1000.0)))
    render_duration_ms = max(80, min(int(asset.duration_ms), allowed_dur_ms))

    return SfxPlacementPlan(
        sfx_start_sec=round(sfx_start_sec, 4),
        render_duration_ms=render_duration_ms,
        sync_mode=asset.sync_mode,
        impact_offset_ms=impact_offset_ms,
        peak_offset_ms=asset.peak_offset_ms,
    )


# Dedicated punchy loudness targets (LUFS) for Image Animation SFX so pops, hits,
# and whooshes are crisp and immediately audible on the timeline (matching preview)
# without clipping (guarded at -1.0 dBFS true peak).
IMAGE_ANIM_SFX_TARGET_LUFS: dict[str, float] = {
    "pop": -18.0,
    "click": -18.5,
    "ui": -18.0,
    "whoosh": -19.0,
    "riser": -19.0,
    "hit": -18.0,
    "ambient": -24.0,
}
IMAGE_ANIM_MAX_TRUE_PEAK_DBFS = -1.0


def compute_image_anim_sfx_gain_db(
    category: str,
    asset_lufs: float,
    asset_peak_dbfs: float,
    gain_offset_db: float = 0.0,
) -> float:
    """Compute audible, non-clipping gain (dB) for Image Animation SFX clips."""
    target_lufs = IMAGE_ANIM_SFX_TARGET_LUFS.get(category, -18.5) + float(gain_offset_db)
    effective_asset_lufs = asset_lufs if -60.0 <= asset_lufs <= -1.0 else -18.0
    gain_db = target_lufs - effective_asset_lufs

    # Hard true-peak ceiling guard so rendered WAV never clips
    max_safe_gain_db = IMAGE_ANIM_MAX_TRUE_PEAK_DBFS - float(asset_peak_dbfs)
    gain_db = min(gain_db, max_safe_gain_db)
    gain_db = max(-24.0, min(18.0, gain_db))
    return round(gain_db, 2)
