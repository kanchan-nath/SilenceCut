"""Core logic for Track Split & Compound (V2 -> V3 Duplicate + Native Compound/Fusion Clips)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from app.core.compound_split_schemas import (
    CompoundSplitPlan,
    CompoundSplitSettings,
    CompoundTrackSummary,
)

DEFAULT_SETTINGS_PATH = Path.home() / ".silencecut" / "compound_split_settings.json"
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")


def get_compound_split_settings_path() -> Path:
    env_override = os.environ.get("SILENCECUT_COMPOUND_SPLIT_SETTINGS_PATH", "").strip()
    if env_override:
        return Path(env_override).expanduser()
    return DEFAULT_SETTINGS_PATH


def load_compound_split_settings() -> CompoundSplitSettings:
    """Load persisted Track Split & Compound settings from disk."""
    path = get_compound_split_settings_path()
    if not path.is_file():
        return CompoundSplitSettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return CompoundSplitSettings()
        return CompoundSplitSettings.model_validate(raw)
    except Exception:
        return CompoundSplitSettings()


def save_compound_split_settings(settings: CompoundSplitSettings) -> CompoundSplitSettings:
    """Atomically persist Track Split & Compound settings to ~/.silencecut/compound_split_settings.json."""
    normalized = CompoundSplitSettings(
        source_track=settings.source_track,
        target_track=settings.target_track,
        source_name=(settings.source_name or "macOS_screen").strip() or "macOS_screen",
        target_name=(settings.target_name or "facecam").strip() or "facecam",
        clip_type=settings.clip_type,
        duplicate_to_target=bool(settings.duplicate_to_target),
        wrap_source=bool(settings.wrap_source),
        wrap_target=bool(settings.wrap_target),
        append_timeline_prefix=bool(settings.append_timeline_prefix),
        dual_stream_split_mode=settings.dual_stream_split_mode,
    )
    path = get_compound_split_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(normalized.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp_path, path)
    return normalized


def _sanitize_prefix(timeline_name: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", (timeline_name or "").strip())
    return re.sub(r"_+", "_", cleaned).strip("_")[:48]


def resolve_compound_name(
    base_name: str,
    *,
    timeline_name: str = "",
    append_prefix: bool = False,
    existing_names: list[str] | None = None,
) -> str:
    """Resolve final Compound/Fusion clip name with optional timeline prefix and collision suffix."""
    cleaned_base = (base_name or "").strip() or "Compound_Clip"
    if append_prefix and timeline_name.strip():
        prefix = _sanitize_prefix(timeline_name)
        candidate = f"{prefix}_{cleaned_base}" if prefix else cleaned_base
    else:
        candidate = cleaned_base

    taken = {(n or "").strip().lower() for n in (existing_names or []) if n}
    if candidate.lower() not in taken:
        return candidate

    idx = 2
    while f"{candidate}_{idx}".lower() in taken and idx < 999:
        idx += 1
    return f"{candidate}_{idx}"


def _is_track_already_wrapped(track: CompoundTrackSummary | None, expected_name: str) -> bool:
    if track is None or track.clip_count != 1:
        return False
    if track.has_compound_clip or track.has_fusion_clip:
        if not expected_name.strip():
            return True
        target_lower = expected_name.strip().lower()
        return any(target_lower in (n or "").lower() for n in track.clip_names)
    return False


def compute_compound_split_plan(
    tracks: list[CompoundTrackSummary],
    *,
    settings: CompoundSplitSettings,
    timeline_name: str = "",
    existing_pool_names: list[str] | None = None,
) -> CompoundSplitPlan:
    """Compute a dry-run plan for duplicating source_track -> target_track and wrapping both."""
    by_idx = {t.track_index: t for t in tracks}
    src = by_idx.get(settings.source_track)
    dst = by_idx.get(settings.target_track)

    pool_names = list(existing_pool_names or [])
    resolved_source = resolve_compound_name(
        settings.source_name,
        timeline_name=timeline_name,
        append_prefix=settings.append_timeline_prefix,
        existing_names=pool_names,
    )
    resolved_target = resolve_compound_name(
        settings.target_name,
        timeline_name=timeline_name,
        append_prefix=settings.append_timeline_prefix,
        existing_names=[*pool_names, resolved_source],
    )

    if src is None or src.clip_count == 0:
        return CompoundSplitPlan(
            can_run=False,
            resolved_source_name=resolved_source,
            resolved_target_name=resolved_target,
            summary=f"Track V{settings.source_track} has no video clips to duplicate or wrap.",
        )

    source_already = _is_track_already_wrapped(src, settings.source_name)
    target_already = _is_track_already_wrapped(dst, settings.target_name)
    ultrawide_count = max(0, int(src.ultrawide_clip_count or 0))
    detected_dual_stream = ultrawide_count > 0
    legacy_crushed_warning = bool(src.has_legacy_compound or (dst is not None and dst.has_legacy_compound))

    will_duplicate = bool(settings.duplicate_to_target) and not target_already and (dst is None or dst.clip_count == 0)
    will_wrap_source = bool(settings.wrap_source) and not source_already
    will_wrap_target = bool(settings.wrap_target) and not target_already and (will_duplicate or (dst is not None and dst.clip_count > 0))

    kind_label = "Fusion Clip" if settings.clip_type == "fusion" else "Compound Clip"

    if source_already and (not settings.duplicate_to_target or target_already):
        summary = (
            f"Track V{settings.source_track} ({settings.source_name}) and V{settings.target_track} "
            f"({settings.target_name}) are already wrapped — re-run safety will skip double-nesting."
        )
    else:
        actions: list[str] = []
        if will_duplicate:
            actions.append(
                f"duplicate {src.clip_count} clip(s) V{settings.source_track}→V{settings.target_track} (video only)"
            )
        if detected_dual_stream and settings.dual_stream_split_mode != "off":
            if settings.dual_stream_split_mode == "left_on_source_right_on_target":
                actions.append(f"1:1 native-crop {ultrawide_count} ultrawide clip(s) (V{settings.source_track}=Left, V{settings.target_track}=Right)")
            else:
                actions.append(f"1:1 native-crop {ultrawide_count} ultrawide clip(s) (V{settings.source_track}=Right, V{settings.target_track}=Left)")
        if will_wrap_source:
            actions.append(f"wrap V{settings.source_track} as {kind_label} '{resolved_source}'")
        if will_wrap_target:
            actions.append(f"wrap V{settings.target_track} as {kind_label} '{resolved_target}'")
        summary = (
            "Will " + ", ".join(actions) + "."
            if actions
            else f"No changes needed on V{settings.source_track}/V{settings.target_track}."
        )

    return CompoundSplitPlan(
        can_run=True,
        will_duplicate=will_duplicate,
        will_wrap_source=will_wrap_source,
        will_wrap_target=will_wrap_target,
        source_already_compound=source_already,
        target_already_compound=target_already,
        detected_dual_stream=detected_dual_stream,
        ultrawide_clip_count=ultrawide_count,
        legacy_crushed_warning=legacy_crushed_warning,
        resolved_source_name=resolved_source,
        resolved_target_name=resolved_target,
        summary=summary,
    )
