"""Deterministic plan.js generators for SilenceCut Features 13, 14, and 15.

- Feature 13 (`kinetic`): Pure word-onset kinetic typography (fastest, zero AI matting).
- Feature 14 (`motion_graphics`): Animated HUD cards, progress bars, 3D solids, and callout boxes.
- Feature 15 (`eclipse`): Swiss/Japanese alternating light/dark posters, red geometric accents,
  CC0 cut-out imagery (`art/*.webp`), and signature red-to-black eclipse finale.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.motion_schemas import (
    AspectRatio,
    MotionDensity,
    MotionSlot,
    MotionStyle,
    MotionTheme,
    MotionWord,
)

ASPECT_DIMENSIONS: dict[AspectRatio, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
}

AVAILABLE_ART_ASSETS: tuple[str, ...] = (
    "bino.webp",
    "bulb.webp",
    "bust.webp",
    "bust_body.webp",
    "buzz.webp",
    "chair.webp",
    "chimp.webp",
    "cine.webp",
    "diver.webp",
    "eye0.webp",
    "eye1.webp",
    "gramo.webp",
    "hand.webp",
    "helmet.webp",
    "hourglass.webp",
    "magnet.webp",
    "panel.webp",
    "reel.webp",
    "saturn.webp",
    "sr71.webp",
    "stone.webp",
    "tv.webp",
    "typew.webp",
    "watch_face.webp",
)

_KEYWORD_TO_ART: tuple[tuple[tuple[str, ...], str], ...] = (
    (("time", "clock", "hour", "minute", "second", "fast", "slow", "wait", "deadline"), "hourglass.webp"),
    (("watch", "schedule", "timing", "sync"), "watch_face.webp"),
    (("idea", "think", "smart", "brain", "ai", "model", "prompt", "insight"), "bulb.webp"),
    (("eye", "look", "see", "focus", "attention", "retention", "hook", "view"), "eye0.webp"),
    (("speed", "jet", "rocket", "fast", "turbo", "launch", "scale", "10x"), "sr71.webp"),
    (("space", "orbit", "world", "global", "universe", "future", "planet"), "saturn.webp"),
    (("video", "film", "camera", "edit", "cut", "timeline", "resolve", "cinema", "b-roll", "broll"), "cine.webp"),
    (("audio", "voice", "sound", "mic", "music", "podcast", "clean"), "gramo.webp"),
    (("code", "write", "script", "type", "text", "build", "ship", "dev", "app"), "typew.webp"),
    (("magnet", "attract", "viral", "growth", "audience", "pull"), "magnet.webp"),
    (("search", "find", "discover", "scan", "detect", "analyze"), "bino.webp"),
    (("screen", "tv", "monitor", "display", "youtube", "channel", "stream"), "tv.webp"),
    (("hand", "click", "touch", "manual", "control", "build", "make"), "hand.webp"),
    (("deep", "dive", "under", "hidden", "secret", "explore"), "diver.webp"),
    (("reel", "short", "clip", "loop", "tape"), "reel.webp"),
    (("system", "control", "panel", "dashboard", "setting", "knob", "tool"), "panel.webp"),
)

_DENSITY_CONFIG: dict[MotionDensity, dict[str, float]] = {
    "subtle": {"target_slot_sec": 3.4, "gap_sec": 3.6, "max_slots": 8},
    "balanced": {"target_slot_sec": 3.0, "gap_sec": 1.6, "max_slots": 12},
    "dense": {"target_slot_sec": 2.6, "gap_sec": 0.0, "max_slots": 20},
}


def get_aspect_dimensions(aspect_ratio: AspectRatio) -> tuple[int, int]:
    """Return (width, height) in pixels for the requested aspect ratio."""
    return ASPECT_DIMENSIONS.get(aspect_ratio, (1080, 1920))


def pick_art_asset(text: str, slot_index: int) -> str:
    """Choose a semantically relevant CC0 cut-out image from bundled assets/img/."""
    lower = text.lower()
    for keywords, filename in _KEYWORD_TO_ART:
        if any(kw in lower for kw in keywords):
            return filename
    return AVAILABLE_ART_ASSETS[slot_index % len(AVAILABLE_ART_ASSETS)]


def words_from_script(script_text: str, total_duration_sec: float | None = None) -> list[MotionWord]:
    """Convert raw script text into evenly paced word onset timestamps."""
    tokens = [tok.strip() for tok in re.split(r"\s+", (script_text or "").strip()) if tok.strip()]
    if not tokens:
        tokens = ["SilenceCut", "motion", "graphics", "ready", "for", "Resolve"]

    default_dur = max(3.0, len(tokens) * 0.34)
    dur = float(total_duration_sec) if total_duration_sec and total_duration_sec > 0.5 else default_dur
    step = dur / max(1, len(tokens))

    out: list[MotionWord] = []
    for idx, tok in enumerate(tokens):
        start = round(idx * step, 3)
        end = round(min(dur, (idx + 1) * step - 0.02 if step > 0.06 else (idx + 1) * step), 3)
        if end <= start:
            end = round(start + 0.08, 3)
        out.append(MotionWord(word=tok, start=start, end=end))
    return out


def _choose_world(theme: MotionTheme, index: int) -> str:
    if theme == "light":
        return "light"
    if theme == "dark":
        return "dark"
    return "light" if index % 2 == 0 else "dark"


def _split_headline_subtext(words: list[MotionWord]) -> tuple[str, str]:
    texts = [w.word for w in words if w.word.strip()]
    if not texts:
        return "MOTION BEAT", ""
    if len(texts) <= 4:
        return " ".join(texts), ""
    split_at = min(4, max(2, len(texts) // 2))
    headline = " ".join(texts[:split_at])
    subtext = " ".join(texts[split_at : split_at + 6])
    return headline, subtext


def plan_motion_slots(
    words: list[MotionWord],
    *,
    style: MotionStyle,
    theme: MotionTheme = "auto",
    density: MotionDensity = "balanced",
    total_duration_sec: float | None = None,
) -> list[MotionSlot]:
    """Partition timed words into clean visual B-roll slots matched to density and style."""
    clean_words = sorted(
        [w for w in words if w.word.strip()],
        key=lambda w: (w.start, w.end),
    )
    if not clean_words:
        clean_words = words_from_script(
            "SilenceCut automated motion graphics directly on DaVinci Resolve Track V2",
            total_duration_sec=total_duration_sec or 6.0,
        )

    timeline_end = max(
        float(total_duration_sec or 0.0),
        max((w.end for w in clean_words), default=3.0),
        3.0,
    )
    cfg = _DENSITY_CONFIG[density]
    target_slot = cfg["target_slot_sec"]
    gap_sec = cfg["gap_sec"]
    max_slots = int(cfg["max_slots"])

    slots: list[MotionSlot] = []
    cursor = max(0.0, clean_words[0].start)
    slot_idx = 0

    while cursor < timeline_end - 0.35 and slot_idx < max_slots:
        window_end = min(timeline_end, cursor + target_slot)
        slot_words = [w for w in clean_words if w.end > cursor and w.start < window_end]

        if not slot_words:
            # Advance to next available word if any
            upcoming = [w for w in clean_words if w.start >= window_end]
            if not upcoming:
                break
            cursor = upcoming[0].start
            continue

        # Snap slot end cleanly to the last word inside the window (min 1.8s)
        actual_start = round(max(0.0, cursor), 3)
        last_word_end = max(w.end for w in slot_words)
        actual_end = round(min(timeline_end, max(actual_start + 1.8, min(window_end + 0.35, last_word_end + 0.18))), 3)
        if actual_end - actual_start < 1.0:
            actual_end = round(min(timeline_end, actual_start + 1.8), 3)
        if actual_end <= actual_start + 0.25:
            break

        headline, subtext = _split_headline_subtext(slot_words)
        spoken_cue = " ".join(w.word for w in slot_words)
        world = _choose_world(theme, slot_idx)
        art_asset = None if style == "kinetic" else pick_art_asset(spoken_cue, slot_idx)

        kicker_prefix = {
            "kinetic": "KINETIC",
            "motion_graphics": "HUD // DATA",
            "eclipse": "POSTER",
        }[style]

        slots.append(
            MotionSlot(
                id=f"{style}_{slot_idx + 1:02d}",
                index=slot_idx,
                start_sec=actual_start,
                end_sec=actual_end,
                duration_sec=round(actual_end - actual_start, 3),
                style=style,
                world=world,  # type: ignore[arg-type]
                headline=headline,
                subtext=subtext,
                kicker=f"{kicker_prefix} {slot_idx + 1:02d}",
                art_asset=art_asset,
                words=slot_words,
                spoken_cue=spoken_cue,
            )
        )
        slot_idx += 1
        cursor = actual_end + gap_sec

    if not slots:
        dur = round(max(3.0, timeline_end), 3)
        headline, subtext = _split_headline_subtext(clean_words)
        slots.append(
            MotionSlot(
                id=f"{style}_01",
                index=0,
                start_sec=0.0,
                end_sec=dur,
                duration_sec=dur,
                style=style,
                world=_choose_world(theme, 0),  # type: ignore[arg-type]
                headline=headline,
                subtext=subtext,
                kicker=f"{style.upper()} 01",
                art_asset=None if style == "kinetic" else pick_art_asset(headline, 0),
                words=clean_words,
                spoken_cue=" ".join(w.word for w in clean_words),
            )
        )

    return slots


def _word_lines_for_slot(
    slot: MotionSlot,
    scene_t0: float,
    scene_t1: float,
    *,
    max_words_per_line: int,
    font_size: int,
    weight: int = 800,
    uppercase: bool = False,
    line_gap: int | None = None,
) -> list[dict[str, Any]]:
    """Build Eclipse `type[].lines` with exact per-word onset times relative to scene_t0."""
    words = slot.words or words_from_script(slot.headline, total_duration_sec=slot.duration_sec)
    # Rebase word timestamps cleanly into [scene_t0, scene_t1)
    first_w_start = words[0].start if words else 0.0
    span = max(0.4, (words[-1].end - first_w_start) if words else slot.duration_sec)
    target_span = max(0.4, (scene_t1 - scene_t0) * 0.78)

    timed_pairs: list[list[Any]] = []
    for idx, w in enumerate(words[: max_words_per_line * 3]):
        rel = (w.start - first_w_start) / span if span > 0 else idx / max(1, len(words))
        onset = round(scene_t0 + 0.08 + rel * target_span, 3)
        txt = w.word.upper() if uppercase else w.word
        timed_pairs.append([txt, onset])

    lines: list[dict[str, Any]] = []
    gap = line_gap or int(round(font_size * 1.08))
    for line_idx in range(0, len(timed_pairs), max_words_per_line):
        chunk = timed_pairs[line_idx : line_idx + max_words_per_line]
        lines.append(
            {
                "size": font_size,
                "x": 0,
                "y": (line_idx // max_words_per_line) * gap,
                "weight": weight,
                "ls": -0.03,
                "words": chunk,
            }
        )
    return lines


def _build_kinetic_scene(
    slot: MotionSlot,
    t0: float,
    t1: float,
    width: int,
    height: int,
    accent: str,
) -> dict[str, Any]:
    """Feature 13: Pure kinetic typography, minimal hairline Swiss grid, ultra-fast render."""
    cx = width // 2
    cy = height // 2
    margin_x = int(width * 0.09)
    base_size = int(min(width, height) * 0.115)
    is_dark = slot.world == "dark"
    fg = "#f4f2ee" if is_dark else "#0c0b0b"

    lines = _word_lines_for_slot(
        slot,
        t0,
        t1,
        max_words_per_line=2 if width <= height else 4,
        font_size=base_size,
        weight=800,
        uppercase=slot.index % 2 == 1,
    )

    layers: list[dict[str, Any]] = [
        {"k": "hair", "x": cx, "y": int(height * 0.11), "w": int(width * 0.82), "h": 2, "o": 0.35},
        {"k": "hair", "x": cx, "y": int(height * 0.89), "w": int(width * 0.82), "h": 2, "o": 0.35},
        {
            "k": "micro",
            "x": margin_x,
            "y": int(height * 0.085),
            "text": f"SC // {slot.kicker}",
            "size": 24,
            "color": accent,
            "align": "left",
        },
        {
            "k": "micro",
            "x": width - margin_x,
            "y": int(height * 0.915),
            "text": f"{slot.start_sec:05.2f}S — {slot.end_sec:05.2f}S",
            "size": 22,
            "align": "right",
        },
        {
            "k": "rect",
            "x": margin_x + 48,
            "y": int(height * 0.28),
            "w": 96,
            "h": 10,
            "fill": accent,
            "enter": {"x": -120, "dur": 0.38, "ease": "out5", "fade": True},
        },
    ]

    return {
        "id": slot.id,
        "t0": round(t0, 3),
        "t1": round(t1, 3),
        "world": slot.world,
        "cam": {"x": 0, "y": 0, "z": 1.0, "vz": 0.018, "vx": 0, "vy": -8, "r": 0},
        "in": {"dir": "up" if slot.index % 2 == 0 else "right", "amt": 260, "dur": 0.36},
        "out": {"dir": "up", "amt": 180, "dur": 0.22},
        "layers": layers,
        "type": [
            {
                "x": margin_x,
                "y": int(cy - base_size * 1.35),
                "d": 1.0,
                "color": fg,
                "lines": lines,
            }
        ],
    }


def _build_motion_graphics_scene(
    slot: MotionSlot,
    t0: float,
    t1: float,
    width: int,
    height: int,
    accent: str,
) -> dict[str, Any]:
    """Feature 14: Animated HUD cards, progress bars, 3D flat-shaded solids, and callout badges."""
    cx = width // 2
    cy = height // 2
    margin_x = int(width * 0.08)
    is_dark = slot.world == "dark"
    fg = "#f5f5f5" if is_dark else "#0d0d0d"
    card_bg = "rgba(22,22,26,0.88)" if is_dark else "rgba(255,255,255,0.92)"
    card_border = "rgba(255,255,255,0.16)" if is_dark else "rgba(15,15,18,0.14)"
    shapes = ("ico", "cube", "octa")
    solid_shape = shapes[slot.index % len(shapes)]
    card_w = int(width * 0.82)
    pct = min(98, 42 + ((slot.index + 1) * 17) % 55)

    lines = _word_lines_for_slot(
        slot,
        t0,
        t1,
        max_words_per_line=3 if width <= height else 5,
        font_size=int(min(width, height) * 0.082),
        weight=800,
    )

    hud_html = (
        f'<div style="width:{card_w}px;padding:28px 34px;border-radius:22px;'
        f'background:{card_bg};border:2px solid {card_border};'
        f'box-shadow:0 24px 60px rgba(0,0,0,0.22);font-family:IT,sans-serif;color:{fg};">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;">'
        f'<span style="font-size:20px;font-weight:700;letter-spacing:0.14em;color:{accent};">{slot.kicker}</span>'
        f'<span style="font-size:22px;font-weight:800;">{pct}%</span>'
        f'</div>'
        f'<div style="height:12px;border-radius:999px;background:rgba(128,128,128,0.22);overflow:hidden;">'
        f'<div class="sc-bar" style="height:100%;width:{pct}%;background:{accent};border-radius:999px;"></div>'
        f'</div>'
        f'<div style="margin-top:16px;font-size:24px;opacity:0.78;white-space:normal;line-height:1.25;">'
        f'{(slot.subtext or slot.spoken_cue)[:72]}'
        f'</div>'
        f'</div>'
    )

    layers: list[dict[str, Any]] = [
        {
            "k": "matrix",
            "x": int(width * 0.84),
            "y": int(height * 0.14),
            "size": 150,
            "n": 13,
            "seed": slot.index + 3,
            "o": 0.22,
        },
        {
            "k": "solid",
            "shape": solid_shape,
            "x": int(width * 0.72),
            "y": int(height * 0.34),
            "r": int(min(width, height) * 0.145),
            "speed": 1.35,
            "ph": slot.index * 0.8,
            "d": 0.85,
            "enter": {"y": -140, "k": 0.7, "dur": 0.48, "ease": "out5", "fade": True},
        },
        {
            "k": "pill",
            "x": margin_x + 120,
            "y": int(height * 0.14),
            "text": f"BEAT {slot.index + 1:02d}",
            "enter": {"x": -100, "dur": 0.4, "fade": True},
        },
        {
            "k": "html",
            "x": cx,
            "y": int(height * 0.75),
            "html": hud_html,
            "z": 45,
            "enter": {"y": 140, "dur": 0.5, "ease": "out5", "fade": True},
        },
    ]

    if slot.art_asset:
        layers.append(
            {
                "k": "img",
                "src": slot.art_asset,
                "x": int(width * 0.25),
                "y": int(height * 0.35),
                "w": int(min(width, height) * 0.32),
                "d": 0.9,
                "sway": [8, 6, 1.3],
                "enter": {"y": 120, "k": 0.88, "dur": 0.46, "fade": True},
            }
        )

    return {
        "id": slot.id,
        "t0": round(t0, 3),
        "t1": round(t1, 3),
        "world": slot.world,
        "cam": {"x": 0, "y": 0, "z": 1.0, "vz": 0.022, "vx": 6 if slot.index % 2 == 0 else -6, "vy": 0, "r": 0},
        "in": {"dir": "left" if slot.index % 2 == 0 else "right", "amt": 420, "dur": 0.42},
        "out": {"dir": "zoom", "amt": 1.45, "dur": 0.24},
        "layers": layers,
        "type": [
            {
                "x": margin_x,
                "y": int(cy - min(width, height) * 0.05),
                "d": 1.05,
                "color": fg,
                "lines": lines,
            }
        ],
    }


def _build_eclipse_scene(
    slot: MotionSlot,
    t0: float,
    t1: float,
    width: int,
    height: int,
    accent: str,
    *,
    is_final: bool,
) -> dict[str, Any]:
    """Feature 15: Swiss/Japanese Eclipse videographics poster + red-to-black eclipse finale."""
    cx = width // 2
    cy = height // 2
    margin_x = int(width * 0.075)
    is_dark = True if is_final else (slot.world == "dark")
    world = "dark" if is_final else slot.world
    fg = "#f4f2ee" if is_dark else "#0a0909"
    disc_r = int(min(width, height) * 0.28)

    lines = _word_lines_for_slot(
        slot,
        t0,
        t1,
        max_words_per_line=2 if width <= height else 4,
        font_size=int(min(width, height) * 0.105),
        weight=800,
    )

    layers: list[dict[str, Any]] = [
        {
            "k": "disc",
            "x": cx if is_final else int(width * (0.64 if slot.index % 2 == 0 else 0.36)),
            "y": int(height * (0.44 if is_final else 0.40)),
            "r": disc_r,
            "color": accent,
            "d": 0.72,
            "enter": {"k": 0.55, "dur": 0.48, "ease": "out5", "fade": True},
        },
        {
            "k": "dots",
            "x": cx if is_final else int(width * (0.64 if slot.index % 2 == 0 else 0.36)),
            "y": int(height * (0.44 if is_final else 0.40)),
            "r": int(disc_r * 1.18),
            "n": 48,
            "color": accent,
            "spin": 10 if slot.index % 2 == 0 else -10,
            "d": 0.8,
        },
        {
            "k": "roundel",
            "x": int(width * 0.84),
            "y": int(height * 0.12),
            "r": 48,
            "mid": f"{slot.index + 1}",
            "text": "SILENCECUT ECLIPSE  ·  POSTER  ·  ",
        },
        {
            "k": "barcode",
            "x": int(width * 0.19),
            "y": int(height * 0.90),
            "w": 220,
            "h": 44,
            "seed": slot.index + 5,
            "text": f"SC-{slot.index + 1:02d}-{slot.id.upper()}",
        },
        {
            "k": "marquee",
            "x": 0,
            "y": int(height * 0.19),
            "size": int(min(width, height) * 0.11),
            "text": (slot.headline.split()[0] if slot.headline.split() else "ECLIPSE").upper(),
            "n": 5,
            "v": -130,
            "color": "rgba(255,255,255,0.08)" if is_dark else "rgba(10,9,9,0.07)",
            "z": 5,
        },
    ]

    if is_final:
        dur = max(0.8, t1 - t0)
        layers.append(
            {
                "k": "eclipse",
                "x": cx,
                "y": int(height * 0.44),
                "r": disc_r,
                "a": round(t0 + dur * 0.22, 3),
                "b": round(t0 + dur * 0.72, 3),
                "z": 35,
            }
        )
    elif slot.art_asset:
        layers.append(
            {
                "k": "img",
                "src": slot.art_asset,
                "x": int(width * (0.58 if slot.index % 2 == 0 else 0.42)),
                "y": int(height * 0.42),
                "w": int(min(width, height) * 0.56),
                "d": 0.96,
                "z": 28,
                "sway": [10, 8, 1.2],
                "enter": {"y": 160, "k": 0.85, "dur": 0.5, "ease": "out5", "fade": True},
            }
        )

    return {
        "id": slot.id,
        "t0": round(t0, 3),
        "t1": round(t1, 3),
        "world": world,
        "cam": {
            "x": 0,
            "y": 0,
            "z": 1.0,
            "vz": 0.025,
            "vx": -10 if slot.index % 2 == 0 else 10,
            "vy": -6,
            "r": 0,
        },
        "in": {"dir": "right" if slot.index % 2 == 0 else "up", "amt": 520, "dur": 0.45},
        "out": {"dir": "zoom" if is_final else "left", "amt": 1.6 if is_final else 260, "dur": 0.26},
        "layers": layers,
        "type": [
            {
                "x": margin_x,
                "y": int(height * 0.64),
                "d": 1.08,
                "color": fg,
                "shadow": is_dark,
                "lines": lines,
            }
        ],
    }


def generate_plan_js(
    slots: list[MotionSlot],
    *,
    style: MotionStyle,
    accent_color: str = "#d30d0f",
    aspect_ratio: AspectRatio = "9:16",
    fps: int = 30,
    name: str = "SilenceCut Motion",
) -> str:
    """Compile planned slots into a seek-safe HyperFrames/GSAP `plan.js` ES module.

    Scenes are packed contiguously starting at `0.0s` inside `plan.js` so HyperFrames
    renders one compact master `.mp4` with zero wasted black frames; FFmpeg then splits
    each scene slice back to its exact DaVinci Resolve timeline `start_sec`.
    """
    width, height = get_aspect_dimensions(aspect_ratio)
    scenes: list[dict[str, Any]] = []
    packed_t = 0.0

    for idx, slot in enumerate(slots):
        dur = max(0.8, round(slot.duration_sec, 3))
        t0 = round(packed_t, 3)
        t1 = round(packed_t + dur, 3)
        packed_t = t1

        if style == "kinetic":
            scenes.append(_build_kinetic_scene(slot, t0, t1, width, height, accent_color))
        elif style == "motion_graphics":
            scenes.append(_build_motion_graphics_scene(slot, t0, t1, width, height, accent_color))
        else:
            scenes.append(
                _build_eclipse_scene(
                    slot,
                    t0,
                    t1,
                    width,
                    height,
                    accent_color,
                    is_final=(idx == len(slots) - 1),
                )
            )

    plan_obj: dict[str, Any] = {
        "name": name,
        "style": style,
        "width": width,
        "height": height,
        "fps": fps,
        "dur": round(max(1.0, packed_t), 3),
        "red": accent_color,
        "scenes": scenes,
    }
    return f"export const PLAN = {json.dumps(plan_obj, indent=2)};\n"
