"""Native OpenTimelineIO (OTIO) LinearTimeWarp engine for zero-reencode speed changes.

Transforms DaVinci Resolve exported `.otio` JSON timelines so V1 and A1 clips are
retimed in exact frame-locked sync (`1.0x`, `1.25x`, `1.5x`) either across the
entire timeline or strictly within a Mark In / Mark Out range (cleanly splitting
boundary clips when Mark In/Out falls mid-clip).
"""

from __future__ import annotations

import copy
from typing import Any

from app.core.speed_schemas import (
    SpeedClipInfo,
    SpeedPreviewResponse,
    SpeedScope,
)

_EPS_SPEED = 1e-4


def _rt_rate(rt: dict[str, Any] | None, fallback: float) -> float:
    if not isinstance(rt, dict):
        return fallback
    rate = float(rt.get("rate") or 0.0)
    return rate if rate > 0.0 else fallback


def _rt_value(rt: dict[str, Any] | None) -> float:
    if not isinstance(rt, dict):
        return 0.0
    return float(rt.get("value") or 0.0)


def _rt_to_seconds(rt: dict[str, Any] | None, fallback_rate: float) -> float:
    rate = _rt_rate(rt, fallback_rate)
    return _rt_value(rt) / rate


def _make_rt(value: float, rate: float) -> dict[str, Any]:
    return {
        "OTIO_SCHEMA": "RationalTime.1",
        "rate": float(rate),
        "value": float(value),
    }


def _quantize_sec_to_tl_frames(sec: float, tl_fps: float, minimum_frames: int = 1) -> tuple[int, float]:
    """Quantize a duration in seconds to integer timeline frames to prevent V1/A1 drift."""
    frames = max(minimum_frames, int(round(max(0.0, sec) * tl_fps)))
    return frames, frames / tl_fps


def _sec_to_rate_value(sec: float, rate: float) -> float:
    """Convert exact timeline seconds to a RationalTime value at `rate`."""
    return float(round(sec * rate))


def _resolve_clip_source_range(clip: dict[str, Any], tl_fps: float) -> dict[str, Any] | None:
    """Return a mutable copy of a Clip's effective source_range (falling back to available_range)."""
    sr = clip.get("source_range")
    if isinstance(sr, dict) and isinstance(sr.get("duration"), dict) and isinstance(sr.get("start_time"), dict):
        return copy.deepcopy(sr)

    # Fallback: check active media reference available_range
    active_key = clip.get("active_media_reference_key") or "DEFAULT_MEDIA"
    refs = clip.get("media_references")
    if isinstance(refs, dict):
        ref = refs.get(active_key) or refs.get("DEFAULT_MEDIA")
        if isinstance(ref, dict) and isinstance(ref.get("available_range"), dict):
            ar = ref["available_range"]
            if isinstance(ar.get("duration"), dict) and isinstance(ar.get("start_time"), dict):
                return copy.deepcopy(ar)

    # Legacy single media_reference
    mr = clip.get("media_reference")
    if isinstance(mr, dict) and isinstance(mr.get("available_range"), dict):
        ar = mr["available_range"]
        if isinstance(ar.get("duration"), dict) and isinstance(ar.get("start_time"), dict):
            return copy.deepcopy(ar)

    return None


def _get_existing_time_scalar(clip: dict[str, Any]) -> float:
    """Read the combined LinearTimeWarp time_scalar already attached to a Clip (default 1.0)."""
    effects = clip.get("effects")
    if not isinstance(effects, list):
        return 1.0
    scalar = 1.0
    for eff in effects:
        if not isinstance(eff, dict):
            continue
        schema = str(eff.get("OTIO_SCHEMA") or "")
        if schema.startswith("LinearTimeWarp"):
            val = float(eff.get("time_scalar") or 1.0)
            if val > 0.0:
                scalar *= val
    return scalar if scalar > 0.0 else 1.0


def _set_clip_time_scalar(clip: dict[str, Any], speed_factor: float) -> None:
    """Replace any existing LinearTimeWarp effects with a single clean LinearTimeWarp (or remove for 1.0x)."""
    effects = clip.get("effects")
    kept: list[dict[str, Any]] = []
    if isinstance(effects, list):
        for eff in effects:
            if isinstance(eff, dict) and str(eff.get("OTIO_SCHEMA") or "").startswith("LinearTimeWarp"):
                continue
            kept.append(eff)

    if abs(speed_factor - 1.0) > _EPS_SPEED:
        label = f"SilenceCut_{speed_factor:g}x"
        kept.append(
            {
                "OTIO_SCHEMA": "LinearTimeWarp.1",
                "effect_name": "LinearTimeWarp",
                "metadata": {},
                "name": label,
                "time_scalar": float(speed_factor),
            }
        )
    clip["effects"] = kept


def _build_subclip(
    template_clip: dict[str, Any],
    src_start_value: float,
    new_tl_dur_sec: float,
    clip_rate: float,
    target_speed: float,
) -> dict[str, Any]:
    """Create a deep-copied OTIO Clip with exact source_range and LinearTimeWarp."""
    sub = copy.deepcopy(template_clip)
    dur_val = max(1.0, _sec_to_rate_value(new_tl_dur_sec, clip_rate))
    sub["source_range"] = {
        "OTIO_SCHEMA": "TimeRange.1",
        "start_time": _make_rt(src_start_value, clip_rate),
        "duration": _make_rt(dur_val, clip_rate),
    }
    _set_clip_time_scalar(sub, target_speed)
    return sub


def _make_gap(dur_sec: float, rate: float) -> dict[str, Any]:
    return {
        "OTIO_SCHEMA": "Gap.1",
        "name": "",
        "metadata": {},
        "effects": [],
        "markers": [],
        "source_range": {
            "OTIO_SCHEMA": "TimeRange.1",
            "start_time": _make_rt(0.0, rate),
            "duration": _make_rt(max(1.0, _sec_to_rate_value(dur_sec, rate)), rate),
        },
    }


def _retime_track_children(
    children: list[dict[str, Any]],
    tl_fps: float,
    speed_factor: float,
    scope: SpeedScope,
    mark_in_sec: float | None,
    mark_out_sec: float | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Retime clips (and matching gaps) on a single OTIO track, returning (new_children, stats)."""
    eps = 0.5 / max(1.0, tl_fps)
    use_range = (
        scope == "marked_range"
        and mark_in_sec is not None
        and mark_out_sec is not None
        and mark_out_sec > mark_in_sec + eps
    )

    new_children: list[dict[str, Any]] = []
    cur_sec = 0.0
    orig_total_sec = 0.0
    new_total_sec = 0.0
    retimed_clips = 0
    split_clips = 0
    unchanged_clips = 0

    for item in children:
        if not isinstance(item, dict):
            new_children.append(item)
            continue

        schema = str(item.get("OTIO_SCHEMA") or "")

        # Transitions have zero timeline duration in OTIO; preserve untouched.
        if schema.startswith("Transition"):
            new_children.append(copy.deepcopy(item))
            continue

        # Gaps
        if schema.startswith("Gap"):
            sr = item.get("source_range")
            if not isinstance(sr, dict) or not isinstance(sr.get("duration"), dict):
                new_children.append(copy.deepcopy(item))
                continue
            gap_rate = _rt_rate(sr.get("duration"), tl_fps)
            gap_dur = _rt_to_seconds(sr.get("duration"), tl_fps)
            tl_start = cur_sec
            tl_end = cur_sec + gap_dur
            cur_sec = tl_end
            orig_total_sec += gap_dur

            if not use_range:
                _, scaled_sec = _quantize_sec_to_tl_frames(gap_dur / speed_factor, tl_fps, minimum_frames=1)
                new_children.append(_make_gap(scaled_sec, gap_rate))
                new_total_sec += scaled_sec
            else:
                assert mark_in_sec is not None and mark_out_sec is not None
                ov_s = max(tl_start, mark_in_sec)
                ov_e = min(tl_end, mark_out_sec)
                if ov_e - ov_s <= eps:
                    new_children.append(copy.deepcopy(item))
                    new_total_sec += gap_dur
                else:
                    before = max(0.0, ov_s - tl_start)
                    inside = max(0.0, ov_e - ov_s)
                    after = max(0.0, tl_end - ov_e)
                    _, inside_scaled = _quantize_sec_to_tl_frames(inside / speed_factor, tl_fps, minimum_frames=1)
                    combined = before + inside_scaled + after
                    new_children.append(_make_gap(combined, gap_rate))
                    new_total_sec += combined
            continue

        # Clips
        if schema.startswith("Clip"):
            sr = _resolve_clip_source_range(item, tl_fps)
            if sr is None:
                new_children.append(copy.deepcopy(item))
                unchanged_clips += 1
                continue

            clip_rate = _rt_rate(sr.get("duration"), tl_fps)
            src_start_val = _rt_value(sr.get("start_time"))
            # Ensure start_time uses the same rate as duration if they differ
            start_rate = _rt_rate(sr.get("start_time"), clip_rate)
            if abs(start_rate - clip_rate) > 1e-3:
                src_start_val = (src_start_val / start_rate) * clip_rate

            clip_dur = _rt_to_seconds(sr.get("duration"), tl_fps)
            existing_scalar = _get_existing_time_scalar(item)

            tl_start = cur_sec
            tl_end = cur_sec + clip_dur
            cur_sec = tl_end
            orig_total_sec += clip_dur

            if not use_range:
                # Entire timeline: retime whole clip to speed_factor
                target_dur_sec = clip_dur * (existing_scalar / speed_factor)
                _, exact_new_sec = _quantize_sec_to_tl_frames(target_dur_sec, tl_fps, minimum_frames=1)
                new_clip = _build_subclip(item, src_start_val, exact_new_sec, clip_rate, speed_factor)
                new_children.append(new_clip)
                new_total_sec += exact_new_sec
                retimed_clips += 1
                continue

            assert mark_in_sec is not None and mark_out_sec is not None
            ov_s = max(tl_start, mark_in_sec)
            ov_e = min(tl_end, mark_out_sec)

            if ov_e - ov_s <= eps:
                # Completely outside Mark In / Mark Out
                new_children.append(copy.deepcopy(item))
                new_total_sec += clip_dur
                unchanged_clips += 1
                continue

            fully_inside = (ov_s <= tl_start + eps) and (ov_e >= tl_end - eps)
            if fully_inside:
                target_dur_sec = clip_dur * (existing_scalar / speed_factor)
                _, exact_new_sec = _quantize_sec_to_tl_frames(target_dur_sec, tl_fps, minimum_frames=1)
                new_clip = _build_subclip(item, src_start_val, exact_new_sec, clip_rate, speed_factor)
                new_children.append(new_clip)
                new_total_sec += exact_new_sec
                retimed_clips += 1
                continue

            # Partial overlap: split cleanly at Mark In and/or Mark Out
            split_clips += 1
            d1_raw = max(0.0, ov_s - tl_start)
            d2_raw = max(0.0, ov_e - ov_s)
            d3_raw = max(0.0, tl_end - ov_e)

            consumed_orig_sec = 0.0

            if d1_raw > eps:
                _, d1_exact = _quantize_sec_to_tl_frames(d1_raw, tl_fps, minimum_frames=1)
                part1 = _build_subclip(item, src_start_val, d1_exact, clip_rate, existing_scalar)
                new_children.append(part1)
                new_total_sec += d1_exact
                consumed_orig_sec += d1_exact

            # Middle (inside Mark In / Mark Out)
            mid_src_start = src_start_val + round(consumed_orig_sec * existing_scalar * clip_rate)
            d2_target_sec = d2_raw * (existing_scalar / speed_factor)
            _, d2_new_exact = _quantize_sec_to_tl_frames(d2_target_sec, tl_fps, minimum_frames=1)
            part2 = _build_subclip(item, mid_src_start, d2_new_exact, clip_rate, speed_factor)
            new_children.append(part2)
            new_total_sec += d2_new_exact
            retimed_clips += 1
            consumed_orig_sec += d2_raw

            if d3_raw > eps:
                _, d3_exact = _quantize_sec_to_tl_frames(d3_raw, tl_fps, minimum_frames=1)
                tail_src_start = src_start_val + round(consumed_orig_sec * existing_scalar * clip_rate)
                part3 = _build_subclip(item, tail_src_start, d3_exact, clip_rate, existing_scalar)
                new_children.append(part3)
                new_total_sec += d3_exact
            continue

        # Any other OTIO schema (e.g. Stack): keep as-is
        new_children.append(copy.deepcopy(item))

    return new_children, {
        "original_duration_sec": round(orig_total_sec, 3),
        "new_duration_sec": round(new_total_sec, 3),
        "retimed_clips": retimed_clips,
        "split_clips": split_clips,
        "unchanged_clips": unchanged_clips,
    }


def _infer_timeline_fps(otio_data: dict[str, Any], fallback_fps: float = 24.0) -> float:
    gst = otio_data.get("global_start_time")
    if isinstance(gst, dict):
        rate = float(gst.get("rate") or 0.0)
        if rate > 0.0:
            return rate
    tracks = (otio_data.get("tracks") or {}).get("children") or []
    for tr in tracks:
        if isinstance(tr, dict) and tr.get("kind") == "Video":
            for child in tr.get("children") or []:
                sr = (child or {}).get("source_range") if isinstance(child, dict) else None
                if isinstance(sr, dict):
                    rate = _rt_rate(sr.get("duration"), 0.0)
                    if rate > 0.0:
                        return rate
    return fallback_fps if fallback_fps > 0.0 else 24.0


def patch_otio_timeline(
    otio_data: dict[str, Any],
    *,
    speed_factor: float,
    scope: SpeedScope = "entire_timeline",
    video_track_index: int = 1,
    audio_track_index: int = 1,
    mark_in_sec: float | None = None,
    mark_out_sec: float | None = None,
    new_timeline_name: str | None = None,
    timeline_fps: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Patch an exported Resolve `.otio` timeline dict with synced V1 + A1 LinearTimeWarp.

    Returns `(patched_otio_dict, stats_dict)`.
    """
    patched = copy.deepcopy(otio_data)
    tl_fps = float(timeline_fps) if (timeline_fps and timeline_fps > 0.0) else _infer_timeline_fps(patched)

    if new_timeline_name and new_timeline_name.strip():
        patched["name"] = new_timeline_name.strip()

    tracks_stack = patched.get("tracks")
    if not isinstance(tracks_stack, dict) or not isinstance(tracks_stack.get("children"), list):
        raise ValueError("Invalid OTIO timeline: missing tracks.children list.")

    v_counter = 0
    a_counter = 0
    v_stats: dict[str, Any] = {
        "original_duration_sec": 0.0,
        "new_duration_sec": 0.0,
        "retimed_clips": 0,
        "split_clips": 0,
        "unchanged_clips": 0,
    }
    a_stats: dict[str, Any] = {
        "original_duration_sec": 0.0,
        "new_duration_sec": 0.0,
        "retimed_clips": 0,
        "split_clips": 0,
        "unchanged_clips": 0,
    }

    for tr in tracks_stack["children"]:
        if not isinstance(tr, dict):
            continue
        kind = str(tr.get("kind") or "")
        if kind == "Video":
            v_counter += 1
            if v_counter == video_track_index:
                new_kids, v_stats = _retime_track_children(
                    tr.get("children") or [],
                    tl_fps=tl_fps,
                    speed_factor=speed_factor,
                    scope=scope,
                    mark_in_sec=mark_in_sec,
                    mark_out_sec=mark_out_sec,
                )
                tr["children"] = new_kids
        elif kind == "Audio":
            a_counter += 1
            if a_counter == audio_track_index:
                new_kids, a_stats = _retime_track_children(
                    tr.get("children") or [],
                    tl_fps=tl_fps,
                    speed_factor=speed_factor,
                    scope=scope,
                    mark_in_sec=mark_in_sec,
                    mark_out_sec=mark_out_sec,
                )
                tr["children"] = new_kids

    orig_dur = v_stats["original_duration_sec"] or a_stats["original_duration_sec"]
    new_dur = v_stats["new_duration_sec"] or a_stats["new_duration_sec"]
    time_saved = round(orig_dur - new_dur, 3)

    return patched, {
        "timeline_fps": tl_fps,
        "original_duration_sec": round(orig_dur, 3),
        "new_duration_sec": round(new_dur, 3),
        "time_saved_sec": time_saved,
        "retimed_video_clips": int(v_stats["retimed_clips"]),
        "retimed_audio_clips": int(a_stats["retimed_clips"]),
        "split_clips": int(v_stats["split_clips"]),
        "unchanged_video_clips": int(v_stats["unchanged_clips"]),
    }


def compute_speed_preview(
    clips: list[SpeedClipInfo],
    *,
    speed_factor: float,
    scope: SpeedScope,
    mark_in_sec: float | None = None,
    mark_out_sec: float | None = None,
) -> SpeedPreviewResponse:
    """Compute instant duration & time-saved preview for the Speed Pacing tab."""
    use_range = (
        scope == "marked_range"
        and mark_in_sec is not None
        and mark_out_sec is not None
        and mark_out_sec > mark_in_sec + 1e-3
    )

    orig_total = 0.0
    new_total = 0.0
    affected = 0
    split_count = 0
    unchanged = 0

    for c in clips:
        dur = max(0.0, c.tl_end - c.tl_start)
        orig_total += dur
        if not use_range:
            new_total += dur / speed_factor
            affected += 1
        else:
            assert mark_in_sec is not None and mark_out_sec is not None
            ov_s = max(c.tl_start, mark_in_sec)
            ov_e = min(c.tl_end, mark_out_sec)
            if ov_e - ov_s <= 0.02:
                new_total += dur
                unchanged += 1
            else:
                inside = ov_e - ov_s
                outside = max(0.0, dur - inside)
                new_total += outside + (inside / speed_factor)
                affected += 1
                if outside > 0.02:
                    split_count += 1

    saved = orig_total - new_total
    pct = (saved / orig_total * 100.0) if orig_total > 0.0 else 0.0
    scope_txt = (
        f"Mark In/Out ({mark_in_sec:.1f}s – {mark_out_sec:.1f}s)"
        if use_range and mark_in_sec is not None and mark_out_sec is not None
        else "entire timeline"
    )
    if abs(speed_factor - 1.0) < _EPS_SPEED:
        summary = f"1.0× normal speed across {scope_txt} ({affected} clip(s))."
    else:
        summary = (
            f"{speed_factor:g}× across {scope_txt}: trims ~{abs(saved):.1f}s "
            f"({abs(pct):.1f}% faster) across {affected} clip(s)."
        )

    return SpeedPreviewResponse(
        speed_factor=speed_factor,
        scope=scope,
        original_duration_sec=round(orig_total, 3),
        new_duration_sec=round(new_total, 3),
        time_saved_sec=round(saved, 3),
        percent_saved=round(pct, 1),
        affected_clips=affected,
        split_clips=split_count,
        unchanged_clips=unchanged,
        summary=summary,
    )
