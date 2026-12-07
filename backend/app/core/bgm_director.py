"""Narrative BGM Director: parses .srt + script into multi-scene cue sheets with harmonic continuity and pre-reveal silence drops."""

from __future__ import annotations

import gc
import hashlib
import json
import re
from typing import Any

CANONICAL_MOODS: tuple[str, ...] = (
    "hook_tension",
    "curious_pluck",
    "tech_explain_minimal",
    "build_momentum",
    "reveal_lift",
    "dramatic_pause",
    "warm_outro",
)

MOOD_ALIASES: dict[str, str] = {
    "hook": "hook_tension",
    "tension": "hook_tension",
    "intro": "hook_tension",
    "curious": "curious_pluck",
    "pluck": "curious_pluck",
    "question": "curious_pluck",
    "explain": "tech_explain_minimal",
    "minimal": "tech_explain_minimal",
    "tech": "tech_explain_minimal",
    "coding": "tech_explain_minimal",
    "tutorial": "tech_explain_minimal",
    "build": "build_momentum",
    "momentum": "build_momentum",
    "montage": "build_momentum",
    "reveal": "reveal_lift",
    "payoff": "reveal_lift",
    "lift": "reveal_lift",
    "dramatic": "dramatic_pause",
    "pause": "dramatic_pause",
    "warning": "dramatic_pause",
    "outro": "warm_outro",
    "warm": "warm_outro",
    "cta": "warm_outro",
}

RELATIVE_KEY_PAIRS: dict[str, str] = {
    "A minor": "C major",
    "C major": "A minor",
    "D minor": "F major",
    "F major": "D minor",
    "E minor": "G major",
    "G major": "E minor",
}

MOOD_PROFILES: dict[str, dict[str, Any]] = {
    "hook_tension": {
        "label": "Hook - Problem Tension",
        "energy": 0.62,
        "transition_in": "fade_in",
        "transition_out": "crossfade",
        "crossfade_ms": 600,
        "prompt": (
            "Dark modern YouTube tech documentary intro bed, tight muted 8th-note sub pulse, "
            "subtle brushed clock-like tick, warm low-passed analog pad, intriguing tension, "
            "clean vocal pocket at 1-4kHz, strictly instrumental, no vocals, no lead melody, no EDM drops"
        ),
    },
    "curious_pluck": {
        "label": "Curious Exploration",
        "energy": 0.48,
        "transition_in": "crossfade",
        "transition_out": "crossfade",
        "crossfade_ms": 700,
        "prompt": (
            "Soft muted marimba and felt piano plucks, light finger-snap groove, warm Rhodes chords, "
            "curious tech explainer vibe, clean vocal pocket, strictly instrumental, no vocals, no busy lead synth"
        ),
    },
    "tech_explain_minimal": {
        "label": "Technical Walkthrough",
        "energy": 0.36,
        "transition_in": "crossfade",
        "transition_out": "crossfade",
        "crossfade_ms": 800,
        "prompt": (
            "Ultra-clean minimal ambient Rhodes pad, sparse low-passed muted synth pulse, "
            "soft subtle percussion, calm focused coding and architecture background bed, "
            "strictly instrumental, no vocals, no lead melody, no sudden risers"
        ),
    },
    "build_momentum": {
        "label": "Build & Execution",
        "energy": 0.68,
        "transition_in": "crossfade",
        "transition_out": "crossfade",
        "crossfade_ms": 600,
        "prompt": (
            "Tight muted analog bassline, steady crisp brushed percussion, subtle arpeggiated warm synth underlayer, "
            "forward engineering momentum, clean vocal pocket, strictly instrumental, no vocals, no aggressive EDM drop"
        ),
    },
    "reveal_lift": {
        "label": "Payoff & Reveal",
        "energy": 0.74,
        "transition_in": "swell",
        "transition_out": "crossfade",
        "crossfade_ms": 650,
        "prompt": (
            "Warm uplifting major-7th electric piano swell, open airy analog pad, gentle pulsing bass, "
            "rewarding tech breakthrough feel, clean vocal pocket, strictly instrumental, no vocals, no harsh cymbals"
        ),
    },
    "dramatic_pause": {
        "label": "Dramatic Caveat",
        "energy": 0.28,
        "transition_in": "crossfade",
        "transition_out": "crossfade",
        "crossfade_ms": 750,
        "prompt": (
            "Stripped-back deep warm drone pad, distant soft felt piano notes, minimal space for serious narration, "
            "strictly instrumental, no drums, no vocals"
        ),
    },
    "warm_outro": {
        "label": "Warm Takeaway & Outro",
        "energy": 0.44,
        "transition_in": "crossfade",
        "transition_out": "fade_out",
        "crossfade_ms": 800,
        "prompt": (
            "Resolving warm lo-fi Rhodes chords, gentle soft kick and subtle warmth, friendly clean YouTube outro bed, "
            "strictly instrumental, no vocals, no harsh lead"
        ),
    },
}

_TS_PATTERN = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_TAG_PATTERN = re.compile(r"<[^>]+>|\{[^}]+\}")

_REVEAL_TRIGGERS = (
    "actually",
    "here's the secret",
    "here is the secret",
    "turns out",
    "the crazy part",
    "finally",
    "boom",
    "the real reason",
    "plot twist",
    "breakthrough",
    "watch what happens",
)
_BUILD_KEYWORDS = ("build", "install", "run", "step ", "deploy", "render", "generate", "pipeline", "fast", "speed", "benchmark")
_CURIOUS_KEYWORDS = ("why ", "how ", "what if", "wonder", "question", "compare", "versus", "vs ", "problem", "mistake")
_EXPLAIN_KEYWORDS = ("code", "function", "api", "python", "ffmpeg", "architecture", "server", "database", "model", "ram", "cpu", "gpu", "script", "file", "works")
_DRAMATIC_KEYWORDS = ("careful", "warning", "never", "fail", "crash", "mistake", "wrong", "trap", "cost", "don't")


def _ts_to_sec(h: str, m: str, s: str, ms: str) -> float:
    ms_padded = ms.ljust(3, "0")[:3]
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms_padded) / 1000.0


def parse_srt_entries(srt_text: str) -> list[dict[str, Any]]:
    """Parse an SRT subtitle string into sorted [{index, start_sec, end_sec, text}] entries."""
    if not srt_text or not srt_text.strip():
        return []
    cleaned = srt_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", cleaned.strip())
    entries: list[dict[str, Any]] = []

    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        ts_idx = -1
        match = None
        for i, ln in enumerate(lines[:3]):
            m = _TS_PATTERN.search(ln)
            if m:
                ts_idx = i
                match = m
                break
        if match is None:
            continue
        start_sec = _ts_to_sec(*match.groups()[:4])
        end_sec = _ts_to_sec(*match.groups()[4:])
        if end_sec <= start_sec:
            end_sec = start_sec + 0.5
        text_lines = lines[ts_idx + 1 :]
        text = _TAG_PATTERN.sub("", " ".join(text_lines)).strip()
        if not text:
            continue
        entries.append(
            {
                "index": len(entries) + 1,
                "start_sec": round(start_sec, 3),
                "end_sec": round(end_sec, 3),
                "text": text,
            }
        )

    entries.sort(key=lambda e: (e["start_sec"], e["end_sec"]))
    for i, entry in enumerate(entries, start=1):
        entry["index"] = i
    return entries


def _normalize_mood(raw_mood: str | None) -> str:
    val = (raw_mood or "").strip().lower().replace("-", "_").replace(" ", "_")
    if val in CANONICAL_MOODS:
        return val
    for k, target in MOOD_ALIASES.items():
        if k in val:
            return target
    return "tech_explain_minimal"


def _deterministic_seed(key_str: str) -> int:
    digest = hashlib.sha256(key_str.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 99999999


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Cue sheet JSON must be a JSON object.")
    return data


def parse_and_validate_cue_sheet(
    raw_json: str | dict[str, Any],
    timeline_duration_sec: float | None = None,
) -> dict[str, Any]:
    """Validate, sort, clamp, and fill any uncovered gaps in a multi-scene BGM cue sheet."""
    data = _extract_json_object(raw_json) if isinstance(raw_json, str) else dict(raw_json)

    raw_scenes = data.get("scenes") or []
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("Cue sheet must contain at least one scene in 'scenes'.")

    global_bpm = int(max(60, min(180, int(round(float(data.get("global_bpm") or 108))))))
    global_key = str(data.get("global_key") or "A minor").strip() or "A minor"
    preset = str(data.get("preset") or "dynamic_youtube").strip()
    if preset not in ("clean_commentary", "dynamic_youtube", "high_energy_shorts", "flat_lofi"):
        preset = "dynamic_youtube"

    inferred_end = max(float(s.get("end_sec") or 0.0) for s in raw_scenes if isinstance(s, dict))
    target_dur = float(timeline_duration_sec or data.get("timeline_duration_sec") or inferred_end or 30.0)
    target_dur = max(1.0, round(target_dur, 3))

    parsed_scenes: list[dict[str, Any]] = []
    for i, item in enumerate(raw_scenes):
        if not isinstance(item, dict):
            continue
        mood = _normalize_mood(str(item.get("mood") or ""))
        profile = MOOD_PROFILES[mood]
        s_start = max(0.0, min(target_dur - 0.5, float(item.get("start_sec") or 0.0)))
        s_end = max(s_start + 0.5, min(target_dur, float(item.get("end_sec") or target_dur)))
        bpm = int(max(60, min(180, int(round(float(item.get("bpm") or global_bpm))))))
        m_key = str(item.get("musical_key") or global_key).strip() or global_key
        prompt = str(item.get("prompt") or "").strip() or f"{profile['prompt']}, {bpm} BPM, {m_key}"
        seed = int(item.get("seed") or _deterministic_seed(f"{i}:{mood}:{bpm}:{m_key}:{s_start}"))

        parsed_scenes.append(
            {
                "id": str(item.get("id") or f"scene_{i + 1:02d}"),
                "index": i,
                "label": str(item.get("label") or profile["label"]).strip(),
                "mood": mood,
                "start_sec": round(s_start, 3),
                "end_sec": round(s_end, 3),
                "energy": round(max(0.05, min(1.0, float(item.get("energy", profile["energy"])))), 3),
                "bpm": bpm,
                "musical_key": m_key,
                "prompt": prompt,
                "transition_in": str(item.get("transition_in") or profile["transition_in"]).strip(),
                "transition_out": str(item.get("transition_out") or profile["transition_out"]).strip(),
                "crossfade_ms": int(max(0, min(3000, int(item.get("crossfade_ms", profile["crossfade_ms"]))))),
                "seed": seed,
                "audio_path": item.get("audio_path") if isinstance(item.get("audio_path"), str) else None,
            }
        )

    if not parsed_scenes:
        raise ValueError("No valid scene entries found in cue sheet.")

    parsed_scenes.sort(key=lambda s: (s["start_sec"], s["end_sec"]))

    # Clamp leading start to 0.0, resolve overlaps/gaps contiguously, and clamp tail to target_dur
    parsed_scenes[0]["start_sec"] = 0.0
    normalized: list[dict[str, Any]] = [parsed_scenes[0]]
    for cand in parsed_scenes[1:]:
        prev = normalized[-1]
        if cand["end_sec"] <= prev["end_sec"] + 0.25:
            continue
        # Bridge gap or trim overlap cleanly at previous end
        cand["start_sec"] = prev["end_sec"]
        if cand["end_sec"] - cand["start_sec"] >= 0.5:
            normalized.append(cand)

    normalized[-1]["end_sec"] = target_dur
    for idx, sc in enumerate(normalized):
        sc["index"] = idx
        sc["id"] = f"scene_{idx + 1:02d}"
        if idx == 0 and sc["transition_in"] == "crossfade":
            sc["transition_in"] = "fade_in"
        if idx == len(normalized) - 1 and sc["transition_out"] == "crossfade":
            sc["transition_out"] = "fade_out"

    # Normalize silence drops
    raw_drops = data.get("silence_drops") or []
    drops: list[dict[str, Any]] = []
    for d in raw_drops:
        if not isinstance(d, dict):
            continue
        d_start = max(0.2, min(target_dur - 0.4, float(d.get("start_sec") or 0.0)))
        d_end = max(d_start + 0.25, min(target_dur - 0.1, float(d.get("end_sec") or (d_start + 0.85))))
        if d_end - d_start < 0.2:
            continue
        drops.append(
            {
                "start_sec": round(d_start, 3),
                "end_sec": round(d_end, 3),
                "fade_out_ms": int(max(20, min(1000, int(d.get("fade_out_ms", 140))))),
                "fade_in_ms": int(max(20, min(1500, int(d.get("fade_in_ms", 200))))),
                "reason": str(d.get("reason") or "Pre-reveal silence drop").strip(),
            }
        )
    drops.sort(key=lambda d: d["start_sec"])

    return {
        "version": str(data.get("version") or "1.0"),
        "video_title": str(data.get("video_title") or "").strip(),
        "timeline_duration_sec": target_dur,
        "global_bpm": global_bpm,
        "global_key": global_key,
        "preset": preset,
        "scenes": normalized,
        "silence_drops": drops,
    }


def _classify_window_mood(text: str) -> str:
    low = text.lower()
    if any(k in low for k in _REVEAL_TRIGGERS):
        return "reveal_lift"
    if any(k in low for k in _BUILD_KEYWORDS):
        return "build_momentum"
    if any(k in low for k in _DRAMATIC_KEYWORDS):
        return "dramatic_pause"
    if any(k in low for k in _CURIOUS_KEYWORDS) or "?" in low:
        return "curious_pluck"
    if any(k in low for k in _EXPLAIN_KEYWORDS):
        return "tech_explain_minimal"
    return "tech_explain_minimal"


def _try_local_llm_cue_sheet(
    srt_text: str,
    script_text: str,
    duration_sec: float,
    video_title: str,
    preset: str,
) -> dict[str, Any] | None:
    """Optional local mlx-lm Qwen2.5-3B-4bit cue sheet generator with strict cleanup and safe fallback."""
    try:
        from mlx_lm import generate, load  # type: ignore
    except Exception:
        return None

    model = None
    tokenizer = None
    try:
        model, tokenizer = load("mlx-community/Qwen2.5-3B-Instruct-4bit")
        prompt = (
            "Return ONLY valid JSON for a YouTube tech background music cue sheet.\n"
            f"Duration: {duration_sec:.1f}s. Preset: {preset}. Title: {video_title or 'Tech Video'}.\n"
            "Allowed moods: hook_tension, curious_pluck, tech_explain_minimal, build_momentum, reveal_lift, dramatic_pause, warm_outro.\n"
            "Include 3-6 contiguous scenes covering 0.0 to duration and 1-3 silence_drops (0.8s before reveals).\n"
            f"SRT:\n{srt_text[:2800]}\nScript:\n{script_text[:1200]}\nJSON:"
        )
        out = generate(model, tokenizer, prompt=prompt, max_tokens=1100, verbose=False)
        return parse_and_validate_cue_sheet(out, timeline_duration_sec=duration_sec)
    except Exception:
        return None
    finally:
        del model, tokenizer
        gc.collect()
        try:
            import mlx.core as mx  # type: ignore

            mx.metal.clear_cache()
        except Exception:
            pass


def generate_cue_sheet_from_srt(
    srt_text: str,
    script_text: str = "",
    timeline_duration_sec: float | None = None,
    video_title: str = "",
    preset: str = "dynamic_youtube",
    use_local_llm: bool = False,
) -> dict[str, Any]:
    """Generate a pro YouTube multi-scene BGM cue sheet from .srt captions and/or script."""
    entries = parse_srt_entries(srt_text)
    inferred_dur = entries[-1]["end_sec"] if entries else max(20.0, len(script_text.split()) / 2.6)
    duration = max(6.0, round(float(timeline_duration_sec or inferred_dur), 3))

    if use_local_llm:
        llm_sheet = _try_local_llm_cue_sheet(srt_text, script_text, duration, video_title, preset)
        if llm_sheet is not None:
            return llm_sheet

    is_short = duration < 75.0
    effective_preset = preset or ("high_energy_shorts" if is_short else "dynamic_youtube")
    global_bpm = 112 if is_short else 104
    global_key = "A minor"
    relative_major = RELATIVE_KEY_PAIRS.get(global_key, "C major")

    min_scene_sec = max(5.0, min(10.0, duration * 0.24)) if is_short else 15.0
    hook_end = round(min(duration * 0.24, max(min_scene_sec, duration * 0.16)), 3)
    outro_start = round(max(hook_end + min_scene_sec, duration * 0.84), 3)

    # Detect pre-reveal silence drops from SRT trigger lines
    silence_drops: list[dict[str, Any]] = []
    for entry in entries:
        low = entry["text"].lower()
        if any(trig in low for trig in _REVEAL_TRIGGERS):
            drop_end = entry["start_sec"]
            drop_start = max(1.0, drop_end - 0.85)
            if drop_end < duration - 2.0 and (not silence_drops or drop_start - silence_drops[-1]["end_sec"] >= 10.0):
                silence_drops.append(
                    {
                        "start_sec": round(drop_start, 3),
                        "end_sec": round(drop_end, 3),
                        "fade_out_ms": 140,
                        "fade_in_ms": 200,
                        "reason": f"Pre-reveal pause: {entry['text'][:48]}",
                    }
                )
        if len(silence_drops) >= 4:
            break

    # Build raw timeline windows: Hook -> Middle windows -> Outro
    raw_windows: list[tuple[float, float, str]] = [(0.0, hook_end, "hook_tension")]

    mid_span = max(0.0, outro_start - hook_end)
    if mid_span >= 4.0:
        n_mid = max(1, min(5, int(round(mid_span / max(min_scene_sec, 10.0)))))
        step = mid_span / float(n_mid)
        for i in range(n_mid):
            w0 = round(hook_end + i * step, 3)
            w1 = round(hook_end + (i + 1) * step, 3)
            win_text = " ".join(
                e["text"] for e in entries if e["end_sec"] > w0 and e["start_sec"] < w1
            ) or script_text
            mood = _classify_window_mood(win_text)
            raw_windows.append((w0, w1, mood))

    if duration - outro_start >= 3.0:
        raw_windows.append((outro_start, duration, "warm_outro"))
    else:
        w0, _, m = raw_windows[-1]
        raw_windows[-1] = (w0, duration, m)

    # Merge adjacent windows with identical mood
    merged: list[list[Any]] = []
    for w0, w1, mood in raw_windows:
        if merged and merged[-1][2] == mood:
            merged[-1][1] = w1
        else:
            merged.append([w0, w1, mood])

    scenes: list[dict[str, Any]] = []
    for idx, (w0, w1, mood) in enumerate(merged):
        profile = MOOD_PROFILES[mood]
        scene_key = relative_major if mood in ("reveal_lift", "warm_outro") else global_key
        scene_bpm = global_bpm + (4 if mood == "build_momentum" else (-4 if mood == "dramatic_pause" else 0))
        scenes.append(
            {
                "id": f"scene_{idx + 1:02d}",
                "index": idx,
                "label": profile["label"],
                "mood": mood,
                "start_sec": round(w0, 3),
                "end_sec": round(w1, 3),
                "energy": profile["energy"],
                "bpm": scene_bpm,
                "musical_key": scene_key,
                "prompt": f"{profile['prompt']}, {scene_bpm} BPM, {scene_key}",
                "transition_in": "fade_in" if idx == 0 else profile["transition_in"],
                "transition_out": "fade_out" if idx == len(merged) - 1 else profile["transition_out"],
                "crossfade_ms": profile["crossfade_ms"],
                "seed": _deterministic_seed(f"{video_title}:{idx}:{mood}:{scene_bpm}:{scene_key}"),
                "audio_path": None,
            }
        )

    return parse_and_validate_cue_sheet(
        {
            "version": "1.0",
            "video_title": video_title,
            "timeline_duration_sec": duration,
            "global_bpm": global_bpm,
            "global_key": global_key,
            "preset": effective_preset,
            "scenes": scenes,
            "silence_drops": silence_drops,
        },
        timeline_duration_sec=duration,
    )
