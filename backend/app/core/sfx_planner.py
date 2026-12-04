"""Auto-SFX cue planner with peak-offset sync, speech-overlap ducking, and A2/A3 track alternation."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from app.core.sfx_library import (
    VALID_CATEGORIES,
    compute_voice_relative_gain_db,
)
from app.core.sfx_schemas import (
    SfxAsset,
    SfxCategory,
    SfxCue,
    SfxDensity,
    SfxPlanRequest,
    TimeInterval,
    VisualCue,
    WordTimestampInput,
)

DENSITY_COOLDOWN_SEC: dict[SfxDensity, float] = {
    "subtle": 8.0,
    "balanced": 5.0,
    "energetic": 2.5,
}

# Keywords that naturally pair with subtle editing SFX in tech/YouTube narration.
POP_KEYWORDS = {
    "first",
    "second",
    "third",
    "fourth",
    "step",
    "tip",
    "free",
    "instantly",
    "automatically",
    "highlight",
    "button",
    "click",
    "link",
    "number",
    "one",
    "two",
    "three",
}
HIT_KEYWORDS = {
    "boom",
    "stop",
    "mistake",
    "warning",
    "broken",
    "crash",
    "wrong",
    "never",
    "secret",
    "crucial",
    "catch",
    "finally",
}
UI_KEYWORDS = {
    "notification",
    "alert",
    "popup",
    "dashboard",
    "settings",
    "install",
    "download",
    "export",
    "import",
    "terminal",
}


@dataclass(frozen=True)
class RawCandidateCue:
    """Intermediate SFX suggestion prior to asset matching and guardrail filtering."""

    timestamp_sec: float
    category: SfxCategory
    reason: str
    priority: int = 1
    hint_tags: tuple[str, ...] = ()


def is_overlapping_speech(
    timestamp_sec: float,
    speech_intervals: list[TimeInterval],
    tolerance_sec: float = 0.08,
) -> bool:
    """Return True when timestamp_sec falls inside an active dialogue interval."""
    for interval in speech_intervals:
        if (interval.start_sec - tolerance_sec) <= timestamp_sec <= (interval.end_sec + tolerance_sec):
            return True
    return False


def compute_synced_record_frame(
    timestamp_sec: float,
    peak_offset_ms: int,
    timeline_fps: float,
    timeline_start_frame: int = 86400,
) -> int:
    """Convert target timestamp + peak_offset_ms into an exact Resolve timeline frame."""
    aligned_sec = max(0.0, timestamp_sec - (peak_offset_ms / 1000.0))
    return timeline_start_frame + int(round(aligned_sec * timeline_fps))


def _visual_cue_to_candidate(vc: VisualCue) -> RawCandidateCue:
    """Convert a classified VisualCue into a prioritized SFX candidate."""
    if vc.kind == "impact_flash":
        return RawCandidateCue(
            timestamp_sec=vc.timestamp_sec,
            category="hit",
            reason=vc.reason or f"Visual flash / impact (score {vc.score:.2f})",
            priority=3,
            hint_tags=("hit", "impact", "subtle"),
        )
    if vc.kind == "ui_popup":
        cat: SfxCategory = vc.suggested_category if vc.suggested_category in ("ui", "pop", "click") else "pop"
        return RawCandidateCue(
            timestamp_sec=vc.timestamp_sec,
            category=cat,
            reason=vc.reason or f"Localized visual pop-in (score {vc.score:.2f})",
            priority=2,
            hint_tags=(cat, "pop", "ui", "subtle"),
        )
    if vc.kind in ("zoom_motion", "motion_peak"):
        cat = vc.suggested_category if vc.suggested_category in ("riser", "whoosh") else "riser"
        return RawCandidateCue(
            timestamp_sec=vc.timestamp_sec,
            category=cat,
            reason=vc.reason or f"Sustained visual motion (score {vc.score:.2f})",
            priority=2,
            hint_tags=(cat, "whoosh", "motion"),
        )
    return RawCandidateCue(
        timestamp_sec=vc.timestamp_sec,
        category=vc.suggested_category or "whoosh",
        reason=vc.reason or f"Visual scene transition (score {vc.score:.2f})",
        priority=3,
        hint_tags=("whoosh", "transition", "fast"),
    )


def _generate_heuristic_candidates(
    words: list[WordTimestampInput],
    visual_cues: list[VisualCue],
    cut_boundaries_sec: list[float],
) -> list[RawCandidateCue]:
    """Deterministic, zero-RAM editorial cue generator from cuts, visual scenes, and words."""
    candidates: list[RawCandidateCue] = []

    for vc in visual_cues:
        candidates.append(_visual_cue_to_candidate(vc))

    for cut_sec in cut_boundaries_sec:
        if cut_sec >= 0.5:
            candidates.append(
                RawCandidateCue(
                    timestamp_sec=cut_sec,
                    category="whoosh",
                    reason="Timeline segment cut",
                    priority=2,
                    hint_tags=("whoosh", "subtle", "short"),
                )
            )

    for item in words:
        clean = re.sub(r"[^a-z0-9]", "", item.word.lower())
        if not clean:
            continue
        if clean in HIT_KEYWORDS:
            candidates.append(
                RawCandidateCue(
                    timestamp_sec=item.start_sec,
                    category="hit",
                    reason=f"Emphasis word '{item.word.strip()}'",
                    priority=2,
                    hint_tags=("hit", "impact", "subtle"),
                )
            )
        elif clean in UI_KEYWORDS:
            candidates.append(
                RawCandidateCue(
                    timestamp_sec=item.start_sec,
                    category="ui",
                    reason=f"Tech/UI cue '{item.word.strip()}'",
                    priority=2,
                    hint_tags=("ui", "click", "pop"),
                )
            )
        elif clean in POP_KEYWORDS:
            candidates.append(
                RawCandidateCue(
                    timestamp_sec=item.start_sec,
                    category="pop",
                    reason=f"Highlight word '{item.word.strip()}'",
                    priority=1,
                    hint_tags=("pop", "subtle"),
                )
            )

    return candidates


def _build_llm_prompt(
    words: list[WordTimestampInput],
    visual_cues: list[VisualCue],
    available_categories: list[SfxCategory],
    script_text: str | None,
    density: SfxDensity,
) -> str:
    compact_transcript = " ".join(f"[{w.start_sec:.2f}]{w.word}" for w in words[:450])
    compact_visuals = [f"{round(v.timestamp_sec, 2)}s:{v.kind}" for v in visual_cues[:80]]
    cats = ", ".join(available_categories)
    return (
        "You are a professional YouTube video editor placing subtle sound effects.\n"
        f"Allowed categories: [{cats}].\n"
        f"Pacing style: {density}. Less is more—only pick high-impact moments.\n"
        f"Detected visual scene events: {compact_visuals}\n"
        f"Optional script context: {(script_text or '')[:1200]}\n"
        f"Timestamped transcript: {compact_transcript}\n\n"
        "Return ONLY a JSON array of objects with keys: "
        '"timestamp_sec" (number), "category" (string from allowed categories), '
        '"reason" (short string), "tags" (array of 1-3 short words). '
        "No markdown fences, no commentary."
    )


def parse_llm_json_candidates(raw_text: str) -> list[RawCandidateCue]:
    """Parse strict JSON array from LLM output, tolerating accidental markdown fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return []

    parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, list):
        return []

    results: list[RawCandidateCue] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        cat = str(entry.get("category", "")).strip().lower()
        if cat not in VALID_CATEGORIES:
            continue
        try:
            ts = float(entry["timestamp_sec"])
        except (KeyError, TypeError, ValueError):
            continue
        if ts < 0.0:
            continue
        reason = str(entry.get("reason", "LLM editorial cue")).strip()[:120]
        raw_tags = entry.get("tags") or []
        tags = tuple(str(t).lower().strip() for t in raw_tags if str(t).strip())
        results.append(
            RawCandidateCue(
                timestamp_sec=ts,
                category=cat,  # type: ignore[arg-type]
                reason=reason or "LLM editorial cue",
                priority=3,
                hint_tags=tags,
            )
        )
    return results


def _query_gemini_candidates(
    prompt: str,
    model: str | None = None,
) -> list[RawCandidateCue]:
    """Call Gemini REST API using GEMINI_API_KEY env var (stdlib urllib only)."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY environment variable is not set.")

    base = os.environ.get(
        "GEMINI_API_BASE",
        "https://generativelanguage.googleapis.com/v1beta/models",
    ).rstrip("/")
    chosen_model = model or "gemini-2.5-flash"
    url = f"{base}/{chosen_model}:generateContent?key={api_key}"
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    parts = data["candidates"][0]["content"]["parts"]
    text = "".join(part.get("text", "") for part in parts)
    return parse_llm_json_candidates(text)


def _query_ollama_candidates(
    prompt: str,
    model: str | None = None,
) -> list[RawCandidateCue]:
    """Call local Ollama /api/generate endpoint configured via OLLAMA_HOST."""
    host = os.environ.get("OLLAMA_HOST", "localhost:11434").strip()
    if not host.startswith(("http://", "https://")):
        host = f"http://{host}"
    chosen_model = model or "qwen2.5:7b"
    url = f"{host.rstrip('/')}/api/generate"
    body = json.dumps(
        {
            "model": chosen_model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.2},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return parse_llm_json_candidates(str(data.get("response", "")))


def _pick_best_asset(
    category: SfxCategory,
    hint_tags: tuple[str, ...],
    by_category: dict[SfxCategory, list[SfxAsset]],
    last_used_by_category: dict[SfxCategory, str],
) -> SfxAsset | None:
    """Match the best local SFX asset by tag overlap while rotating to avoid repeats."""
    pool = by_category.get(category)
    if not pool:
        fallback_order: dict[SfxCategory, tuple[SfxCategory, ...]] = {
            "ui": ("pop", "click"),
            "click": ("pop", "ui"),
            "pop": ("ui", "click"),
            "riser": ("whoosh",),
            "hit": ("pop", "whoosh"),
            "whoosh": ("riser", "hit"),
            "ambient": (),
        }
        for alt in fallback_order.get(category, ()):
            if by_category.get(alt):
                pool = by_category[alt]
                break
    if not pool:
        return None

    last_id = last_used_by_category.get(category)
    hint_set = set(hint_tags)

    def _score(asset: SfxAsset) -> tuple[int, int, int, str]:
        overlap = len(hint_set.intersection(asset.tags))
        not_repeat = 1 if (len(pool) == 1 or asset.id != last_id) else 0
        max_auto_ms = 5000 if category == "riser" else 3500
        crisp_len = 1 if (category == "ambient" or asset.duration_ms <= max_auto_ms) else 0
        return (crisp_len, not_repeat, overlap, asset.name)

    chosen = max(pool, key=_score)
    last_used_by_category[category] = chosen.id
    return chosen


def apply_editorial_guardrails_and_sync(
    candidates: list[RawCandidateCue],
    catalog: list[SfxAsset],
    speech_intervals: list[TimeInterval],
    timeline_fps: float,
    timeline_start_frame: int,
    dialogue_lufs: float,
    density: SfxDensity = "balanced",
    global_gain_offset_db: float = 0.0,
) -> list[SfxCue]:
    """Filter candidates by cooldown, match assets, compute voice-relative gain, and assign A2/A3."""
    if not candidates or not catalog:
        return []

    by_category: dict[SfxCategory, list[SfxAsset]] = {}
    for asset in catalog:
        by_category.setdefault(asset.category, []).append(asset)

    cooldown_sec = DENSITY_COOLDOWN_SEC[density]
    ordered = sorted(candidates, key=lambda c: (c.timestamp_sec, -c.priority))

    selected: list[RawCandidateCue] = []
    for cand in ordered:
        if not selected:
            selected.append(cand)
            continue
        prev = selected[-1]
        if cand.timestamp_sec - prev.timestamp_sec < cooldown_sec:
            if cand.priority > prev.priority:
                selected[-1] = cand
            continue
        selected.append(cand)

    last_used: dict[SfxCategory, str] = {}
    track_busy_until: dict[int, int] = {2: -1, 3: -1}
    cues: list[SfxCue] = []

    for idx, cand in enumerate(selected, start=1):
        asset = _pick_best_asset(cand.category, cand.hint_tags, by_category, last_used)
        if asset is None:
            continue

        overlap_speech = is_overlapping_speech(cand.timestamp_sec, speech_intervals)
        gain_db = compute_voice_relative_gain_db(
            category=asset.category,
            dialogue_lufs=dialogue_lufs,
            asset_lufs=asset.integrated_lufs,
            asset_peak_dbfs=asset.peak_dbfs,
            overlap_speech=overlap_speech,
            global_gain_offset_db=global_gain_offset_db,
        )

        record_frame = compute_synced_record_frame(
            timestamp_sec=cand.timestamp_sec,
            peak_offset_ms=asset.peak_offset_ms,
            timeline_fps=timeline_fps,
            timeline_start_frame=timeline_start_frame,
        )
        duration_frames = max(1, int(round((asset.duration_ms / 1000.0) * timeline_fps)))

        if record_frame >= track_busy_until[2]:
            track_index = 2
        elif record_frame >= track_busy_until[3]:
            track_index = 3
        else:
            track_index = 2 if track_busy_until[2] <= track_busy_until[3] else 3
        track_busy_until[track_index] = record_frame + duration_frames + 1

        cues.append(
            SfxCue(
                id=f"sfx_{idx:03d}",
                timestamp_sec=round(cand.timestamp_sec, 3),
                category=asset.category,
                asset_id=asset.id,
                asset_name=asset.name,
                cached_wav_path=asset.cached_wav_path,
                reason=cand.reason,
                sync_mode=asset.sync_mode,
                peak_offset_ms=asset.peak_offset_ms,
                duration_ms=asset.duration_ms,
                overlap_speech=overlap_speech,
                target_gain_db=gain_db,
                track_index=track_index,
                record_frame=record_frame,
            )
        )

    return cues


def plan_sfx_cues(
    request: SfxPlanRequest,
    catalog: list[SfxAsset],
) -> tuple[list[SfxCue], str]:
    """Generate synchronized SFX cues using the requested provider with safe heuristic fallback."""
    if not catalog:
        return [], "empty_catalog"

    available_categories = sorted({asset.category for asset in catalog})
    provider_used = request.provider
    candidates: list[RawCandidateCue] = []

    if request.provider in ("gemini", "ollama"):
        prompt = _build_llm_prompt(
            words=request.words,
            visual_cues=request.visual_cues,
            available_categories=available_categories,
            script_text=request.script_text,
            density=request.density,
        )
        try:
            if request.provider == "gemini":
                candidates = _query_gemini_candidates(prompt, model=request.model)
            else:
                candidates = _query_ollama_candidates(prompt, model=request.model)
        except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError, KeyError):
            provider_used = f"{request.provider}_fallback_heuristic"
            candidates = []

    if not candidates:
        candidates = _generate_heuristic_candidates(
            words=request.words,
            visual_cues=request.visual_cues,
            cut_boundaries_sec=request.cut_boundaries_sec,
        )
        if provider_used not in ("heuristic", "gemini_fallback_heuristic", "ollama_fallback_heuristic"):
            provider_used = "heuristic"

    cues = apply_editorial_guardrails_and_sync(
        candidates=candidates,
        catalog=catalog,
        speech_intervals=request.speech_intervals,
        timeline_fps=request.timeline_fps,
        timeline_start_frame=request.timeline_start_frame,
        dialogue_lufs=request.dialogue_lufs,
        density=request.density,
        global_gain_offset_db=request.global_gain_offset_db,
    )
    return cues, provider_used
