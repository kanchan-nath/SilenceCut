"""Hybrid Tech & Documentary Video Transitions engine for SilenceCut (Tab 9).

Two-tier architecture engineered for MacBook M2 (16 GB RAM, 256 GB SSD) & Resolve Free 21.2:
- Tier A (Native): Calls DaVinci Resolve 21.1+ TimelineItem:AddTransition() directly for
  zero-disk, real-time GPU dissolves, dips, pushes, slides, and wipes.
- Tier B (Overlay): Streams ultra-short (0.35–0.65s) cached ProRes 4444 Alpha + synced
  PCM SFX `.mov` overlays via FFmpeg stdin (< 35 MB peak RAM, zero Fusion render cache,
  works even when timeline clips have zero handles or sit on separate video tracks).
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.config import PERSISTENT_MEDIA_ROOT
from app.core.ffmpeg_io import resolve_ffmpeg_bin
from app.core.markings_engine import parse_hex_color, probe_mov_metadata
from app.core.media_storage import SHARED_FOLDER_NAME, get_shared_media_dir
from app.core.transitions_schemas import (
    CutDetectionMode,
    FlashDirection,
    OverlayTransitionSettings,
    TimelineCutPoint,
    TransitionAutoMode,
    TransitionPresetId,
    TransitionPresetInfo,
    TransitionSfxId,
)

TRANSITIONS_CACHE_DIR = PERSISTENT_MEDIA_ROOT / SHARED_FOLDER_NAME / "transitions"
SFX_LIBRARY_WHOOSH_DIR = Path(__file__).resolve().parents[3] / "sfx_library" / "whoosh"

LIBRARY_TRANSITION_SFX_FILES: dict[str, str] = {
    "flash_lens_flare": "transition_lens_flare_transition.mp3",
    "flash_swoosh": "transition_clean_fast_swooshaiff_14784.mp3",
    "flash_wind": "transition_mixkit_cinematic_transition_wind_swoosh_1468.wav",
}

TRANSITION_PRESETS: list[TransitionPresetInfo] = [
    # --- Tier A: Native Resolve 21.2 Transitions ---
    TransitionPresetInfo(
        id="cross_dissolve",
        label="Cross Dissolve",
        tier="native",
        category="Dissolve",
        creator_style="Documentary / B-Roll",
        description="Clean native GPU crossfade between B-roll or calm storytelling beats.",
        default_duration_frames=12,
        default_duration_sec=0.5,
        resolve_type="Cross Dissolve",
        resolve_category="simple",
        paired_sfx="none",
        accent_hex="#38BDF8",
    ),
    TransitionPresetInfo(
        id="dip_to_black",
        label="Dip to Black",
        tier="native",
        category="Dissolve",
        creator_style="Chapter Break / Doc",
        description="Classic chapter/act separator that dips smoothly through black.",
        default_duration_frames=16,
        default_duration_sec=0.65,
        resolve_type="Dip To Color Dissolve",
        resolve_category="simple",
        paired_sfx="none",
        accent_hex="#94A3B8",
    ),
    TransitionPresetInfo(
        id="blur_dissolve",
        label="Blur Dissolve",
        tier="native",
        category="Dissolve",
        creator_style="Tech / Modern Explainer",
        description="Soft optical blur blend between talking-head and screen/UI demos.",
        default_duration_frames=10,
        default_duration_sec=0.42,
        resolve_type="Blur Dissolve",
        resolve_category="simple",
        paired_sfx="whoosh",
        accent_hex="#60A5FA",
    ),
    TransitionPresetInfo(
        id="smooth_cut",
        label="Smooth Cut",
        tier="native",
        category="Dissolve",
        creator_style="Talking Head",
        description="Subtle optical-flow morph to soften abrupt talking-head jump cuts.",
        default_duration_frames=6,
        default_duration_sec=0.25,
        resolve_type="Smooth Cut",
        resolve_category="simple",
        paired_sfx="none",
        accent_hex="#34D399",
    ),
    TransitionPresetInfo(
        id="push_left",
        label="Push Slide",
        tier="native",
        category="Motion",
        creator_style="Ishan Sharma / Ali Abdaal",
        description="Snappy lateral push between slides, code demos, or topic cards.",
        default_duration_frames=10,
        default_duration_sec=0.4,
        resolve_type="Push",
        resolve_category="simple",
        paired_sfx="whoosh",
        accent_hex="#F59E0B",
    ),
    TransitionPresetInfo(
        id="slide_left",
        label="Clean Slide",
        tier="native",
        category="Motion",
        creator_style="Ishan Sharma / Ali Abdaal",
        description="Incoming clip slides cleanly over the outgoing shot.",
        default_duration_frames=10,
        default_duration_sec=0.4,
        resolve_type="Slide",
        resolve_category="simple",
        paired_sfx="whoosh",
        accent_hex="#FB923C",
    ),
    TransitionPresetInfo(
        id="edge_wipe",
        label="Edge Wipe",
        tier="native",
        category="Wipe",
        creator_style="Explainer / Comparison",
        description="Crisp linear wipe for before/after and comparison cuts.",
        default_duration_frames=10,
        default_duration_sec=0.4,
        resolve_type="Edge Wipe",
        resolve_category="simple",
        paired_sfx="whoosh",
        accent_hex="#A78BFA",
    ),
    # --- Tier B: Lightweight Cached ProRes 4444 Alpha + Synced SFX Overlays ---
    TransitionPresetInfo(
        id="bright_flash",
        label="Bright Flash Light",
        tier="overlay",
        category="Flash",
        creator_style="AE Flash Light / Screen Switch",
        description=(
            "Bright white-hot core + glowing flashlight sweep (Bottom-to-Top or Full Bloom) "
            "with peak-synced flash SFX — built for Facecam <-> macOS Screen switches."
        ),
        default_duration_frames=10,
        default_duration_sec=0.42,
        paired_sfx="flash_lens_flare",
        accent_hex="#38BDF8",
    ),
    TransitionPresetInfo(
        id="whip_pan_left",
        label="Whip Sweep Left",
        tier="overlay",
        category="Motion",
        creator_style="Ishan Sharma / Ali Abdaal",
        description="High-speed horizontal motion-blur streak sweeping right-to-left + whoosh SFX.",
        default_duration_frames=11,
        default_duration_sec=0.42,
        paired_sfx="whoosh",
        accent_hex="#F59E0B",
    ),
    TransitionPresetInfo(
        id="whip_pan_right",
        label="Whip Sweep Right",
        tier="overlay",
        category="Motion",
        creator_style="Ishan Sharma / Ali Abdaal",
        description="High-speed horizontal motion-blur streak sweeping left-to-right + whoosh SFX.",
        default_duration_frames=11,
        default_duration_sec=0.42,
        paired_sfx="whoosh",
        accent_hex="#F59E0B",
    ),
    TransitionPresetInfo(
        id="film_burn",
        label="Film Burn / Light Leak",
        tier="overlay",
        category="Documentary",
        creator_style="MagnatesMedia / Johnny Harris",
        description="Warm amber/gold organic light-leak flash across the cut + warm burn whoosh.",
        default_duration_frames=14,
        default_duration_sec=0.55,
        paired_sfx="whoosh",
        accent_hex="#FF6B00",
    ),
    TransitionPresetInfo(
        id="paper_rip",
        label="Paper Rip Wipe",
        tier="overlay",
        category="Documentary",
        creator_style="Johnny Harris / Vox / Ali Abdaal",
        description="Tactile textured kraft-paper tear wipe sweeping across the frame + paper rip SFX.",
        default_duration_frames=12,
        default_duration_sec=0.48,
        paired_sfx="paper_rip",
        accent_hex="#E7DCC8",
    ),
    TransitionPresetInfo(
        id="rgb_glitch",
        label="RGB Digital Glitch",
        tier="overlay",
        category="Tech",
        creator_style="Fireship / Tech Channels",
        description="Snappy chromatic R/G/B scanline glitch burst + digital zap SFX.",
        default_duration_frames=9,
        default_duration_sec=0.36,
        paired_sfx="glitch",
        accent_hex="#00E5FF",
    ),
    TransitionPresetInfo(
        id="shutter_flash",
        label="Camera Shutter Flash",
        tier="overlay",
        category="Tech",
        creator_style="MKBHD / Documentary",
        description="Crisp exposure flash + brief dark shutter blink + mechanical shutter click.",
        default_duration_frames=8,
        default_duration_sec=0.32,
        paired_sfx="shutter",
        accent_hex="#FFFFFF",
    ),
    TransitionPresetInfo(
        id="ink_wipe",
        label="Ink Brush Wipe",
        tier="overlay",
        category="Documentary",
        creator_style="MagnatesMedia / Vox",
        description="Organic dark ink-bleed bloom covering the cut + soft brush sweep SFX.",
        default_duration_frames=13,
        default_duration_sec=0.52,
        paired_sfx="whoosh",
        accent_hex="#18181B",
    ),
]

TRANSITION_PRESET_MAP: dict[TransitionPresetId, TransitionPresetInfo] = {
    p.id: p for p in TRANSITION_PRESETS
}


def resolve_effective_sfx(preset_id: TransitionPresetId, requested: TransitionSfxId) -> str:
    """Resolve 'auto' SFX to the preset's paired sound style."""
    if requested != "auto":
        return requested
    spec = TRANSITION_PRESET_MAP.get(preset_id)
    return spec.paired_sfx if spec else "whoosh"


def detect_cut_points(
    items: list[dict[str, Any]],
    *,
    timeline_fps: float = 24.0,
    track_index: int = 1,
) -> list[TimelineCutPoint]:
    """Detect adjacent edit seams between timeline clips on a video track."""
    if len(items) < 2:
        return []

    fps = max(1.0, float(timeline_fps))
    sorted_items = sorted(items, key=lambda x: float(x.get("tl_start") or 0.0))
    cuts: list[TimelineCutPoint] = []
    max_gap_sec = 1.5 / fps

    for idx in range(len(sorted_items) - 1):
        left = sorted_items[idx]
        right = sorted_items[idx + 1]
        left_end = float(left.get("tl_end") or 0.0)
        right_start = float(right.get("tl_start") or 0.0)
        gap = right_start - left_end
        if gap > max_gap_sec:
            continue

        # Estimate handle availability (SilenceCut-trimmed clips typically have src_start_frame > 0)
        right_src_start = float(right.get("src_start_frame") or 0.0)
        left_src_start = float(left.get("src_start_frame") or 0.0)
        has_handles = bool(right.get("has_handles", right_src_start > 4 or left_src_start > 4))

        cut_time = max(0.0, 0.5 * (left_end + right_start))
        cuts.append(
            TimelineCutPoint(
                cut_index=len(cuts),
                time_sec=round(cut_time, 3),
                frame_offset=int(round(cut_time * fps)),
                left_clip_index=int(left.get("clip_index", idx)),
                right_clip_index=int(right.get("clip_index", idx + 1)),
                left_clip_name=str(left.get("name") or f"Clip {idx + 1}"),
                right_clip_name=str(right.get("name") or f"Clip {idx + 2}"),
                has_handles=has_handles,
                track_index=track_index,
                edge_kind="cut",
            )
        )

    return cuts


def detect_track_trigger_points(
    items: list[dict[str, Any]],
    *,
    mode: CutDetectionMode = "adjacent_cuts",
    timeline_fps: float = 24.0,
    track_index: int = 1,
    min_clip_duration_sec: float = 0.0,
) -> list[TimelineCutPoint]:
    """Detect either same-track adjacent cut seams or cross-track clip start/end trigger points.

    Cross-track modes (`clip_starts`, `clip_ends`, `clip_both`) let you trigger an overlay
    transition (e.g. Bright Flash Light on V3/V4) every time a clip appears or disappears on
    a trigger track such as V2 (e.g. macOS screen recording entering over Facecam).
    """
    if mode == "adjacent_cuts":
        return detect_cut_points(items, timeline_fps=timeline_fps, track_index=track_index)

    if not items:
        return []

    fps = max(1.0, float(timeline_fps))
    sorted_items = sorted(items, key=lambda x: float(x.get("tl_start") or 0.0))
    dedup_tol = 1.5 / fps
    raw_events: list[tuple[float, int, str, str, str]] = []

    for idx, clip in enumerate(sorted_items):
        tl_start = max(0.0, float(clip.get("tl_start") or 0.0))
        tl_end = max(tl_start, float(clip.get("tl_end") or tl_start))
        if (tl_end - tl_start) < max(0.0, float(min_clip_duration_sec)):
            continue
        c_idx = int(clip.get("clip_index", idx))
        c_name = str(clip.get("name") or f"Clip {idx + 1}")

        if mode in ("clip_starts", "clip_both"):
            raw_events.append((tl_start, c_idx, f"V{track_index} In", c_name, "clip_start"))
        if mode in ("clip_ends", "clip_both"):
            raw_events.append((tl_end, c_idx, c_name, f"V{track_index} Out", "clip_end"))

    raw_events.sort(key=lambda e: (e[0], 0 if e[4] == "clip_start" else 1))

    points: list[TimelineCutPoint] = []
    for t_sec, c_idx, left_lbl, right_lbl, edge_kind in raw_events:
        if points and abs(t_sec - points[-1].time_sec) <= dedup_tol:
            # Two clips touch back-to-back in clip_both mode: keep a single transition at the seam
            continue
        points.append(
            TimelineCutPoint(
                cut_index=len(points),
                time_sec=round(t_sec, 3),
                frame_offset=int(round(t_sec * fps)),
                left_clip_index=c_idx,
                right_clip_index=c_idx,
                left_clip_name=left_lbl,
                right_clip_name=right_lbl,
                has_handles=False,
                track_index=track_index,
                edge_kind=edge_kind,  # type: ignore[arg-type]
            )
        )

    return points


def auto_select_cuts(
    cuts: list[TimelineCutPoint],
    *,
    mode: TransitionAutoMode = "all_spaced",
    min_spacing_sec: float = 4.0,
    max_count: int = 25,
) -> list[int]:
    """Select well-paced cut indices with a minimum spacing guard so edits never feel spammy."""
    if not cuts:
        return []

    ordered = sorted(cuts, key=lambda c: c.time_sec)
    step = 1
    if mode == "every_2nd":
        step = 2
    elif mode == "every_3rd":
        step = 3

    selected: list[int] = []
    last_time = -1e9

    for pos, cut in enumerate(ordered):
        if mode == "broll_edges":
            # Prefer transitions when clip names change (e.g., talking-head <-> B-roll)
            if cut.left_clip_name == cut.right_clip_name and pos % 2 != 0:
                continue
        elif pos % step != 0:
            continue

        if cut.time_sec - last_time < min_spacing_sec:
            continue

        selected.append(cut.cut_index)
        last_time = cut.time_sec
        if len(selected) >= max_count:
            break

    return selected


def _load_peak_aligned_library_sfx(
    sfx_style: str,
    *,
    n_samples: int,
    sample_rate: int = 48000,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Decode a real SFX file from sfx_library/whoosh and align its loudest peak to midpoint."""
    rel_name = LIBRARY_TRANSITION_SFX_FILES.get(sfx_style)
    if not rel_name:
        return None
    src_path = SFX_LIBRARY_WHOOSH_DIR / rel_name
    if not src_path.is_file():
        return None

    ffmpeg_bin = resolve_ffmpeg_bin()
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_path),
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "-ac",
        "2",
        "-ar",
        str(sample_rate),
        "pipe:1",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0 or len(proc.stdout) < 64:
        return None

    raw = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float64) / 32768.0
    if raw.size < 4:
        return None
    stereo = raw[: (raw.size // 2) * 2].reshape(-1, 2)
    src_len = stereo.shape[0]
    if src_len < 16:
        return None

    # Locate smoothed acoustic energy peak so the audio punch lands right on the flash apex (u=0.5)
    mono_abs = 0.5 * (np.abs(stereo[:, 0]) + np.abs(stereo[:, 1]))
    win = max(8, min(src_len // 4, int(sample_rate * 0.02)))
    env = np.convolve(mono_abs, np.ones(win, dtype=np.float64) / win, mode="same")
    peak_idx = int(np.argmax(env))

    target_mid = n_samples // 2
    out_l = np.zeros(n_samples, dtype=np.float64)
    out_r = np.zeros(n_samples, dtype=np.float64)

    # Copy slice centered on peak_idx into target_mid
    src_start = peak_idx - target_mid
    dst_start = 0
    if src_start < 0:
        dst_start = -src_start
        src_start = 0
    copy_len = min(n_samples - dst_start, src_len - src_start)
    if copy_len <= 0:
        return None

    out_l[dst_start : dst_start + copy_len] = stereo[src_start : src_start + copy_len, 0]
    out_r[dst_start : dst_start + copy_len] = stereo[src_start : src_start + copy_len, 1]

    # Smooth 25ms edge fades so there are never clicks on cut boundaries
    fade_n = max(8, min(n_samples // 5, int(sample_rate * 0.025)))
    fade_in = np.linspace(0.0, 1.0, fade_n, dtype=np.float64)
    fade_out = np.linspace(1.0, 0.0, fade_n, dtype=np.float64)
    out_l[:fade_n] *= fade_in
    out_r[:fade_n] *= fade_in
    out_l[-fade_n:] *= fade_out
    out_r[-fade_n:] *= fade_out
    return out_l, out_r


def write_transition_sfx_wav(
    out_wav_path: str | Path,
    *,
    sfx_style: str,
    duration_sec: float,
    volume_db: float = -9.0,
    seed: int = 42,
    sample_rate: int = 48000,
) -> Path:
    """Create a crisp 48 kHz stereo PCM transition SFX WAV (real library peak-aligned or NumPy synth)."""
    out = Path(out_wav_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    dur = max(0.2, min(1.5, float(duration_sec)))
    n = max(64, int(round(dur * sample_rate)))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)
    u = t / dur
    rng = np.random.default_rng(int(seed))

    lib_audio = _load_peak_aligned_library_sfx(sfx_style, n_samples=n, sample_rate=sample_rate)
    if lib_audio is not None:
        stereo_l, stereo_r = lib_audio
    elif sfx_style in ("flash_synth", "flash_lens_flare", "flash_swoosh", "flash_wind"):
        # High-energy bright flash shimmer + fast upward air whoosh + crisp sub impact at u=0.5
        white = rng.standard_normal(n)
        hp = np.diff(white, prepend=0.0)
        kernel = np.hanning(25)
        kernel /= kernel.sum()
        air = np.convolve(white, kernel, mode="same")
        env_whoosh = np.sin(math.pi * np.clip(u, 0.0, 1.0)) ** 1.4
        env_peak = np.exp(-((u - 0.5) / 0.14) ** 2)
        shimmer = (
            0.35 * np.sin(2.0 * math.pi * (900.0 + 2400.0 * (u ** 1.4)) * t)
            + 0.20 * np.sin(2.0 * math.pi * (1800.0 + 3600.0 * u) * t)
        ) * env_peak
        sub_hit = 0.45 * np.sin(2.0 * math.pi * (95.0 - 45.0 * u) * t) * np.exp(-((u - 0.48) / 0.12) ** 2)
        mono = (air * 1.9 * env_whoosh) + (hp * 0.45 * env_peak) + shimmer + sub_hit
        stereo_l = mono * (0.7 + 0.3 * np.cos(0.5 * math.pi * u))
        stereo_r = np.roll(mono, 14) * (0.7 + 0.3 * np.sin(0.5 * math.pi * u))
    elif sfx_style == "paper_rip":
        # Crisp fibrous tear: high-passed noise bursts modulated by ragged tear envelope
        white = rng.standard_normal(n)
        hp = np.diff(white, prepend=0.0)
        rip_mod = 0.55 + 0.45 * np.sin(2.0 * math.pi * (28.0 * t + 8.0 * u * u))
        env = np.sin(math.pi * np.clip(u, 0.0, 1.0)) ** 0.75
        mono = hp * rip_mod * env * 0.85
        # Subtle stereo spread
        stereo_l = mono
        stereo_r = np.roll(mono, 18) * 0.92
    elif sfx_style == "glitch":
        # Digital FM chirp + bit-crushed burst peaking right at midpoint
        env = np.exp(-((u - 0.5) / 0.24) ** 2)
        carrier = np.sin(2.0 * math.pi * (420.0 * t + 950.0 * u * u))
        mod = np.sign(np.sin(2.0 * math.pi * 62.0 * t))
        noise = rng.standard_normal(n) * 0.35
        raw = (0.65 * carrier * mod + noise) * env
        # Quantize to 5-bit staircase for crisp digital crunch
        mono = np.round(raw * 16.0) / 16.0
        stereo_l = mono
        stereo_r = np.roll(mono, 24) * 0.95
    elif sfx_style == "shutter":
        # Dual transient mechanical click (open + close) centered at midpoint
        c1 = np.exp(-((t - dur * 0.44) / 0.009) ** 2) * (
            0.7 * rng.standard_normal(n) + 0.3 * np.sin(2.0 * math.pi * 1650.0 * t)
        )
        c2 = np.exp(-((t - dur * 0.54) / 0.011) ** 2) * (
            0.6 * rng.standard_normal(n) + 0.4 * np.sin(2.0 * math.pi * 1150.0 * t)
        )
        mono = c1 + 0.85 * c2
        stereo_l = mono
        stereo_r = np.roll(mono, 10)
    else:
        # "whoosh": smooth air-sweep with rising/falling low-pass noise + sub thump
        white = rng.standard_normal(n)
        # Fast 1-pole moving average for warm airy whoosh
        kernel = np.hanning(31)
        kernel /= kernel.sum()
        smooth_noise = np.convolve(white, kernel, mode="same")
        env = np.sin(math.pi * np.clip(u, 0.0, 1.0)) ** 1.6
        sub = 0.22 * np.sin(2.0 * math.pi * (65.0 + 90.0 * np.sin(math.pi * u)) * t) * env
        mono = smooth_noise * env * 2.4 + sub
        # Subtle L->R pan sweep
        pan_l = np.cos(0.5 * math.pi * u)
        pan_r = np.sin(0.5 * math.pi * u)
        stereo_l = mono * (0.45 + 0.55 * pan_l)
        stereo_r = mono * (0.45 + 0.55 * pan_r)

    # Normalize peak to 0.9 and apply requested volume_db
    peak = max(float(np.max(np.abs(stereo_l))), float(np.max(np.abs(stereo_r))), 1e-6)
    gain = math.pow(10.0, float(volume_db) / 20.0) * (0.9 / peak)
    left_i16 = np.clip(stereo_l * gain * 32767.0, -32768.0, 32767.0).astype(np.int16)
    right_i16 = np.clip(stereo_r * gain * 32767.0, -32768.0, 32767.0).astype(np.int16)

    interleaved = np.empty(n * 2, dtype=np.int16)
    interleaved[0::2] = left_i16
    interleaved[1::2] = right_i16

    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(interleaved.tobytes())

    return out


def compute_overlay_hash(settings: OverlayTransitionSettings) -> str:
    """Deterministic cache key so identical overlay transitions render once and reuse forever."""
    eff_sfx = resolve_effective_sfx(settings.preset_id, settings.sfx_style)
    payload: dict[str, Any] = {
        "v": 1,
        "preset": settings.preset_id,
        "dur": round(float(settings.duration_sec), 3),
        "fps": int(settings.fps),
        "res": settings.resolution,
        "sfx": eff_sfx,
        "vol": round(float(settings.sfx_volume_db), 1),
        "accent": settings.accent_hex.upper(),
        "seed": int(settings.seed),
    }
    if settings.preset_id == "bright_flash":
        payload["v"] = 2
        payload["flash_dir"] = settings.flash_direction
        payload["flash_int"] = round(float(settings.flash_intensity), 2)
        payload["flash_soft"] = round(float(settings.flash_softness), 2)
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def _render_bright_flash_frame(
    u: float,
    width: int,
    height: int,
    accent_rgb: tuple[int, int, int],
    *,
    x_norm: np.ndarray,
    y_norm: np.ndarray,
    streak_noise: np.ndarray,
    direction: FlashDirection = "bottom_to_top",
    intensity: float = 1.0,
    softness: float = 0.55,
) -> np.ndarray:
    """Render an AE-style bright white-core + colored flashlight glow frame at u in [0, 1]."""
    frame = np.zeros((height, width, 4), dtype=np.uint8)
    ar, ag, ab = float(accent_rgb[0]), float(accent_rgb[1]), float(accent_rgb[2])
    u_c = max(0.0, min(1.0, float(u)))
    inten = max(0.4, min(1.6, float(intensity)))
    soft = max(0.15, min(1.0, float(softness)))

    # Asymmetric optical flash envelope: fast punch up to cut midpoint (u=0.48), creamy decay after
    if u_c <= 0.48:
        flash_env = (u_c / 0.48) ** 1.15
    else:
        flash_env = max(0.0, 1.0 - (u_c - 0.48) / 0.52) ** 1.35

    # Full-frame peak bloom right across the edit seam (u=0.40..0.60) so the cut is 100% hidden
    seam_bloom = math.exp(-((u_c - 0.50) / (0.14 + 0.08 * soft)) ** 2)

    if direction == "full_bloom":
        # Exact AE reference style: radial center-bright whiteout + luminous tinted outer aura
        dx = (x_norm[None, :] - 0.5) * 1.15
        dy = (y_norm[:, None] - 0.5) * 1.15
        radial = np.hypot(dx, dy)
        center_falloff = np.clip(1.35 - radial * (0.85 - 0.35 * soft), 0.0, 1.0)
        aura = (center_falloff * flash_env * 0.92 + seam_bloom * 0.72) * inten
        shimmer = 0.92 + 0.08 * streak_noise[:, None]
        energy = np.clip(aura * shimmer, 0.0, 1.6)
    else:
        # Directional flashlight beam sweeping smoothly across the frame
        if direction == "bottom_to_top":
            axis = y_norm[:, None]  # 0 at top, 1 at bottom
            center = 1.18 - 1.36 * u_c
            shimmer_2d = 0.90 + 0.10 * streak_noise[:, None]
        elif direction == "top_to_bottom":
            axis = y_norm[:, None]
            center = -0.18 + 1.36 * u_c
            shimmer_2d = 0.90 + 0.10 * streak_noise[:, None]
        elif direction == "left_to_right":
            axis = x_norm[None, :]
            center = -0.18 + 1.36 * u_c
            shimmer_2d = 0.90 + 0.10 * streak_noise[:, None]
        else:  # right_to_left
            axis = x_norm[None, :]
            center = 1.18 - 1.36 * u_c
            shimmer_2d = 0.90 + 0.10 * streak_noise[:, None]

        # Beam expands at the cut midpoint so it washes the entire frame cleanly
        beam_half_w = (0.18 + 0.42 * soft) + (0.48 * seam_bloom)
        dist = np.abs(axis - center)
        beam = np.clip(1.0 - dist / max(0.08, beam_half_w), 0.0, 1.0) ** (1.6 - 0.65 * soft)

        # Subtle transverse optical vignette so the flashlight feels rounded, not a hard bar
        if direction in ("bottom_to_top", "top_to_bottom"):
            cross_glow = 0.86 + 0.14 * np.clip(1.0 - np.abs(x_norm[None, :] - 0.5) * 1.4, 0.0, 1.0)
        else:
            cross_glow = 0.86 + 0.14 * np.clip(1.0 - np.abs(y_norm[:, None] - 0.5) * 1.4, 0.0, 1.0)

        # Combine directional flashlight wave + full-frame white-out bloom at the cut seam
        energy = (
            beam * cross_glow * (0.45 + 0.75 * flash_env)
            + seam_bloom * (0.62 + 0.25 * soft)
        ) * shimmer_2d * inten
        energy = np.clip(energy, 0.0, 1.6)

    # Outer halo uses tinted flashlight color; inner hot core blows out to pure luminous white
    white_mix = np.clip((energy - 0.35) / 0.55, 0.0, 1.0) ** 1.15
    # Lift accent slightly toward pastel highlight so even deep blue glows like real light
    halo_r = min(255.0, ar * 0.78 + 56.0)
    halo_g = min(255.0, ag * 0.78 + 56.0)
    halo_b = min(255.0, ab * 0.78 + 56.0)

    r_ch = halo_r + (255.0 - halo_r) * white_mix
    g_ch = halo_g + (255.0 - halo_g) * white_mix
    b_ch = halo_b + (255.0 - halo_b) * white_mix
    alpha = np.clip(energy * 0.96, 0.0, 1.0)

    frame[:, :, 0] = np.clip(r_ch, 0.0, 255.0).astype(np.uint8)
    frame[:, :, 1] = np.clip(g_ch, 0.0, 255.0).astype(np.uint8)
    frame[:, :, 2] = np.clip(b_ch, 0.0, 255.0).astype(np.uint8)
    frame[:, :, 3] = np.clip(alpha * 255.0, 0.0, 255.0).astype(np.uint8)
    return frame


def _render_overlay_frame(
    preset_id: TransitionPresetId,
    u: float,
    width: int,
    height: int,
    accent_rgb: tuple[int, int, int],
    *,
    x_norm: np.ndarray,
    y_norm: np.ndarray,
    tear_noise: np.ndarray,
    streak_noise: np.ndarray,
    rng: np.random.Generator,
    flash_direction: FlashDirection = "bottom_to_top",
    flash_intensity: float = 1.0,
    flash_softness: float = 0.55,
) -> np.ndarray:
    """Render one RGBA uint8 frame at normalized progress u in [0, 1] (cut midpoint at u=0.5)."""
    if preset_id == "bright_flash":
        return _render_bright_flash_frame(
            u,
            width,
            height,
            accent_rgb,
            x_norm=x_norm,
            y_norm=y_norm,
            streak_noise=streak_noise,
            direction=flash_direction,
            intensity=flash_intensity,
            softness=flash_softness,
        )

    frame = np.zeros((height, width, 4), dtype=np.uint8)
    ar, ag, ab = accent_rgb
    peak_env = math.sin(math.pi * max(0.0, min(1.0, u)))

    if preset_id in ("whip_pan_left", "whip_pan_right"):
        # Fast directional motion-blur band sweeping smoothly across frame
        center = (1.15 - 1.30 * u) if preset_id == "whip_pan_left" else (-0.15 + 1.30 * u)
        band_w = 0.24 + 0.28 * peak_env
        dist = np.abs(x_norm[None, :] - center)
        band = np.clip(1.0 - dist / max(0.05, band_w), 0.0, 1.0) ** 1.4
        # Combine horizontal speed-streak texture with soft dark/accent core
        alpha = np.clip(band * (0.65 + 0.35 * streak_noise[:, None]) * (0.25 + 0.75 * peak_env), 0.0, 1.0)
        core = np.clip(1.0 - dist / max(0.03, band_w * 0.45), 0.0, 1.0)
        frame[:, :, 0] = np.clip(22 + core * ar * 0.75, 0, 255).astype(np.uint8)
        frame[:, :, 1] = np.clip(24 + core * ag * 0.75, 0, 255).astype(np.uint8)
        frame[:, :, 2] = np.clip(30 + core * ab * 0.75, 0, 255).astype(np.uint8)
        frame[:, :, 3] = (alpha * 255.0).astype(np.uint8)
        return frame

    if preset_id == "film_burn":
        # Warm organic amber/orange light-leak bloom peaking at cut midpoint
        cx1 = 0.25 + 0.55 * u
        cy1 = 0.45 + 0.12 * math.sin(u * math.pi * 2.0)
        cx2 = 0.78 - 0.50 * u
        cy2 = 0.52 - 0.15 * math.cos(u * math.pi)
        d1 = np.hypot((x_norm[None, :] - cx1) * 1.15, (y_norm[:, None] - cy1))
        d2 = np.hypot((x_norm[None, :] - cx2) * 1.10, (y_norm[:, None] - cy2))
        glow = np.clip(1.25 - d1 * 1.15, 0.0, 1.0) ** 1.6 + 0.85 * np.clip(1.15 - d2 * 1.25, 0.0, 1.0) ** 1.7
        glow = np.clip(glow * (peak_env ** 0.75), 0.0, 1.35)
        hot = np.clip((glow - 0.55) / 0.65, 0.0, 1.0)
        frame[:, :, 0] = np.clip(255.0 * np.minimum(1.0, glow * 1.25), 0, 255).astype(np.uint8)
        frame[:, :, 1] = np.clip(115.0 * glow + 140.0 * hot, 0, 255).astype(np.uint8)
        frame[:, :, 2] = np.clip(25.0 * glow + 210.0 * (hot ** 1.6), 0, 255).astype(np.uint8)
        frame[:, :, 3] = np.clip(glow * 245.0, 0, 255).astype(np.uint8)
        return frame

    if preset_id == "paper_rip":
        # Tactile kraft/off-white torn paper sheet sweeping across the cut
        # Enters 0..0.5, covers full frame at 0.5, exits 0.5..1.0
        jagged = tear_noise[:, None] * 0.045
        if u <= 0.5:
            edge = (u / 0.5) * 1.12 - 0.06
            mask = x_norm[None, :] <= (edge + jagged)
            rim = np.abs(x_norm[None, :] - (edge + jagged)) < 0.014
        else:
            edge = ((u - 0.5) / 0.5) * 1.12 - 0.06
            mask = x_norm[None, :] >= (edge + jagged)
            rim = np.abs(x_norm[None, :] - (edge + jagged)) < 0.014

        # Subtle warm paper grain
        grain = (streak_noise[:, None] * 14.0).astype(np.float32)
        frame[:, :, 0] = np.where(rim, 248, np.clip(226 + grain, 0, 255)).astype(np.uint8)
        frame[:, :, 1] = np.where(rim, 244, np.clip(215 + grain, 0, 255)).astype(np.uint8)
        frame[:, :, 2] = np.where(rim, 236, np.clip(196 + grain, 0, 255)).astype(np.uint8)
        frame[:, :, 3] = np.where(mask | rim, 255, 0).astype(np.uint8)
        return frame

    if preset_id == "rgb_glitch":
        # Fireship-style horizontal chromatic RGB glitch bars peaking at midpoint
        n_bars = max(3, int(round(4 + 14 * peak_env)))
        for _ in range(n_bars):
            y0 = int(rng.integers(0, max(1, height - 12)))
            bh = int(rng.integers(max(4, height // 60), max(10, height // 12)))
            y1 = min(height, y0 + bh)
            x0 = int(rng.integers(0, max(1, width // 3)))
            bw = int(rng.integers(width // 4, width))
            x1 = min(width, x0 + bw)
            channel = int(rng.integers(0, 4))
            alpha_v = int(min(255, round(140 + 115 * peak_env)))
            if channel == 0:
                frame[y0:y1, x0:x1] = [0, 235, 255, alpha_v]
            elif channel == 1:
                frame[y0:y1, x0:x1] = [255, 35, 110, alpha_v]
            elif channel == 2:
                frame[y0:y1, x0:x1] = [245, 250, 255, alpha_v]
            else:
                frame[y0:y1, x0:x1] = [18, 22, 32, min(255, alpha_v + 20)]
        # At peak midpoint, briefly add thin scanlines across full frame to hide the cut
        if 0.42 <= u <= 0.58:
            frame[::3, :, 3] = np.maximum(frame[::3, :, 3], 220)
        return frame

    if preset_id == "shutter_flash":
        # Crisp bright flash -> brief dark shutter -> open
        if u < 0.42:
            a = (u / 0.42) ** 1.5
            frame[:, :, :3] = 255
            frame[:, :, 3] = int(round(a * 245))
        elif u < 0.62:
            frame[:, :, :3] = 10
            frame[:, :, 3] = 255
        else:
            a = max(0.0, 1.0 - (u - 0.62) / 0.38) ** 1.4
            frame[:, :, :3] = 255
            frame[:, :, 3] = int(round(a * 210))
        return frame

    # ink_wipe: organic dark ink bloom expanding & receding from center
    dist = np.hypot((x_norm[None, :] - 0.5) * 1.45, (y_norm[:, None] - 0.5))
    wobble = 0.06 * tear_noise[:, None]
    radius = 0.92 * (peak_env ** 0.72)
    alpha = np.clip((radius + wobble - dist) / 0.08, 0.0, 1.0)
    frame[:, :, 0] = 12
    frame[:, :, 1] = 13
    frame[:, :, 2] = 16
    frame[:, :, 3] = (alpha * 255.0).astype(np.uint8)
    return frame


@dataclass(frozen=True)
class OverlayTransitionRenderResult:
    mov_path: str
    mov_filename: str
    file_size_mb: float
    cached: bool
    width: int
    height: int
    fps: int
    duration_sec: float
    has_audio: bool
    has_alpha: bool
    sfx_preview_filename: str | None


def render_overlay_transition_mov(
    settings: OverlayTransitionSettings,
    *,
    cache_dir: Path | None = None,
    force_rerender: bool = False,
) -> OverlayTransitionRenderResult:
    """Render (or load cached) ultra-short ProRes 4444 Alpha + synced PCM SFX overlay `.mov`."""
    spec = TRANSITION_PRESET_MAP.get(settings.preset_id)
    if spec is None or spec.tier != "overlay":
        raise ValueError(f"Preset '{settings.preset_id}' is not an overlay transition.")

    cache_dir = cache_dir if cache_dir is not None else get_shared_media_dir("transitions")
    cache_dir.mkdir(parents=True, exist_ok=True)
    width, height = (1920, 1080) if settings.resolution == "1080p" else (1280, 720)
    fps = int(settings.fps)
    dur = max(0.2, min(1.2, float(settings.duration_sec)))
    eff_sfx = resolve_effective_sfx(settings.preset_id, settings.sfx_style)
    has_audio_req = eff_sfx != "none"

    cache_key = compute_overlay_hash(settings)
    mov_filename = f"SilenceCut_Trans_{settings.preset_id}_{cache_key}.mov"
    mov_path = cache_dir / mov_filename
    wav_filename = f"SilenceCut_TransSfx_{eff_sfx}_{cache_key}.wav"
    wav_path = cache_dir / wav_filename

    if not force_rerender and mov_path.is_file() and mov_path.stat().st_size > 1024:
        meta = probe_mov_metadata(mov_path)
        return OverlayTransitionRenderResult(
            mov_path=str(mov_path.resolve()),
            mov_filename=mov_filename,
            file_size_mb=round(mov_path.stat().st_size / (1024 * 1024), 2),
            cached=True,
            width=meta["width"] or width,
            height=meta["height"] or height,
            fps=fps,
            duration_sec=round(meta["duration_sec"] or dur, 3),
            has_audio=meta["has_audio"],
            has_alpha=meta["has_alpha"],
            sfx_preview_filename=wav_filename if wav_path.is_file() else None,
        )

    if has_audio_req:
        write_transition_sfx_wav(
            wav_path,
            sfx_style=eff_sfx,
            duration_sec=dur,
            volume_db=settings.sfx_volume_db,
            seed=settings.seed,
        )

    total_frames = max(4, int(round(dur * fps)))
    accent_rgb = parse_hex_color(settings.accent_hex)
    rng = np.random.default_rng(int(settings.seed))

    x_norm = np.linspace(0.0, 1.0, width, dtype=np.float32)
    y_norm = np.linspace(0.0, 1.0, height, dtype=np.float32)
    # Smooth procedural 1D profiles reused across frames for fast rendering
    raw_tear = rng.standard_normal(height).astype(np.float32)
    k_tear = np.ones(19, dtype=np.float32) / 19.0
    tear_noise = np.convolve(np.pad(raw_tear, (9, 9), mode="edge"), k_tear, mode="valid")
    streak_noise = np.clip(0.5 + 0.5 * np.sin(y_norm * 75.0 + raw_tear * 0.6), 0.0, 1.0).astype(np.float32)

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
    if has_audio_req:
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
    if has_audio_req:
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

    try:
        for frame_idx in range(total_frames):
            u = frame_idx / float(max(1, total_frames - 1))
            rgba = _render_overlay_frame(
                settings.preset_id,
                u,
                width,
                height,
                accent_rgb,
                x_norm=x_norm,
                y_norm=y_norm,
                tear_noise=tear_noise,
                streak_noise=streak_noise,
                rng=rng,
                flash_direction=settings.flash_direction,
                flash_intensity=settings.flash_intensity,
                flash_softness=settings.flash_softness,
            )
            proc.stdin.write(rgba.tobytes())

        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        ret = proc.wait()
        if ret != 0 or not tmp_mov_path.is_file():
            tmp_mov_path.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg transition ProRes encode failed ({ret}): {stderr_out.strip()}")
    except Exception:
        try:
            proc.kill()
        except OSError:
            pass
        tmp_mov_path.unlink(missing_ok=True)
        raise

    tmp_mov_path.replace(mov_path)
    meta = probe_mov_metadata(mov_path)

    return OverlayTransitionRenderResult(
        mov_path=str(mov_path.resolve()),
        mov_filename=mov_filename,
        file_size_mb=round(mov_path.stat().st_size / (1024 * 1024), 2),
        cached=False,
        width=meta["width"] or width,
        height=meta["height"] or height,
        fps=fps,
        duration_sec=round(meta["duration_sec"] or dur, 3),
        has_audio=meta["has_audio"],
        has_alpha=meta["has_alpha"],
        sfx_preview_filename=wav_filename if has_audio_req and wav_path.is_file() else None,
    )
