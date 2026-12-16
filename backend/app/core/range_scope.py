"""Shared Mark In/Out range scoping utilities used across all SilenceCut features.

Design contract:
- Default scope is Full Track (`use_mark_in_out=False`) until explicitly enabled.
- All range boundaries (`mark_in_sec`, `mark_out_sec`) are in absolute timeline
  seconds relative to timeline start (0.0s).
"""

from __future__ import annotations

from typing import Any, Iterable, Literal, Optional, Sequence, Tuple, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class RangeScopeMixin(BaseModel):
    """Reusable Pydantic mixin for Mark In/Out range scoping on request schemas."""

    use_mark_in_out: bool = Field(
        default=False,
        description="When True, restrict analysis/application to the Resolve Mark In/Out range.",
    )
    mark_in_sec: Optional[float] = Field(
        default=None,
        description="Optional explicit Mark In time in absolute timeline seconds (overrides Resolve mark).",
    )
    mark_out_sec: Optional[float] = Field(
        default=None,
        description="Optional explicit Mark Out time in absolute timeline seconds (overrides Resolve mark).",
    )


def resolve_effective_range(
    use_mark_in_out: bool,
    mark_in_sec: Optional[float] = None,
    mark_out_sec: Optional[float] = None,
    snapshot_mark_in: Optional[float] = None,
    snapshot_mark_out: Optional[float] = None,
    timeline_duration_sec: Optional[float] = None,
) -> Tuple[Optional[float], Optional[float]]:
    """Resolve and validate the effective (start_sec, end_sec) range.

    Returns ``(None, None)`` when ``use_mark_in_out`` is False.
    Raises ``ValueError`` if ``use_mark_in_out`` is True and no valid range is available.
    """
    if not use_mark_in_out:
        return None, None

    eff_in = mark_in_sec if mark_in_sec is not None else snapshot_mark_in
    eff_out = mark_out_sec if mark_out_sec is not None else snapshot_mark_out

    if eff_in is None or eff_out is None:
        raise ValueError(
            "Mark In / Mark Out range is enabled, but no Mark In/Out is set in DaVinci Resolve "
            "or provided manually. Press I and O on your timeline (or enter In/Out seconds)."
        )

    eff_in = max(0.0, float(eff_in))
    eff_out = float(eff_out)
    if timeline_duration_sec is not None and timeline_duration_sec > 0:
        eff_out = min(eff_out, float(timeline_duration_sec))

    if eff_out <= eff_in:
        raise ValueError(
            f"Mark Out ({eff_out:.2f}s) must be greater than Mark In ({eff_in:.2f}s)."
        )

    return round(eff_in, 4), round(eff_out, 4)


def _get_field(item: Any, key: str) -> Any:
    if isinstance(item, dict):
        return item.get(key)
    return getattr(item, key, None)


def filter_items_by_range(
    items: Sequence[T],
    range_start: Optional[float],
    range_end: Optional[float],
    *,
    start_key: str = "start_sec",
    end_key: str = "end_sec",
    mode: Literal["overlap", "contained", "start_in_range"] = "overlap",
    eps: float = 1e-4,
) -> list[T]:
    """Filter timeline items (dicts or Pydantic models) against [range_start, range_end]."""
    if range_start is None or range_end is None:
        return list(items)

    out: list[T] = []
    for item in items:
        s = _get_field(item, start_key)
        e = _get_field(item, end_key)
        if s is None:
            continue
        s_val = float(s)
        e_val = float(e) if e is not None else s_val

        if mode == "overlap":
            if e_val > range_start + eps and s_val < range_end - eps:
                out.append(item)
        elif mode == "contained":
            if s_val >= range_start - eps and e_val <= range_end + eps:
                out.append(item)
        elif mode == "start_in_range":
            if range_start - eps <= s_val <= range_end + eps:
                out.append(item)
        else:
            raise ValueError(f"Unsupported filter mode: {mode}")
    return out


def clip_segments_to_range(
    segments: Iterable[dict[str, Any]],
    range_start: Optional[float],
    range_end: Optional[float],
    *,
    start_key: str = "start",
    end_key: str = "end",
    min_duration: float = 0.01,
) -> list[dict[str, Any]]:
    """Clamp segment dictionaries to [range_start, range_end], dropping non-overlapping ones."""
    if range_start is None or range_end is None:
        return [dict(seg) for seg in segments]

    clipped: list[dict[str, Any]] = []
    for seg in segments:
        s = max(float(seg[start_key]), range_start)
        e = min(float(seg[end_key]), range_end)
        if e - s >= min_duration:
            copy_seg = dict(seg)
            copy_seg[start_key] = round(s, 4)
            copy_seg[end_key] = round(e, 4)
            clipped.append(copy_seg)
    return clipped


def filter_cuts_to_range(
    cuts: Sequence[T],
    range_start: Optional[float],
    range_end: Optional[float],
    *,
    time_key: str = "time_sec",
    eps: float = 1e-4,
) -> list[T]:
    """Filter point-in-time events (cuts, SFX hits, markers) to [range_start, range_end]."""
    if range_start is None or range_end is None:
        return list(cuts)
    out: list[T] = []
    for c in cuts:
        t = _get_field(c, time_key)
        if t is None:
            continue
        t_val = float(t)
        if range_start - eps <= t_val <= range_end + eps:
            out.append(c)
    return out


def preserve_outside_range_segments(
    timeline_duration_sec: float,
    kept_inside_segments: Sequence[dict[str, Any]],
    range_start: float,
    range_end: float,
    *,
    preserve_outside: bool = True,
    start_key: str = "start",
    end_key: str = "end",
    min_duration: float = 0.01,
) -> list[dict[str, Any]]:
    """Build final kept_segments for Silence Removal inside a Mark In/Out range.

    - When ``preserve_outside=True`` (default): preserves [0, range_start] and
      [range_end, timeline_duration_sec] intact around the silence-cut segments
      inside [range_start, range_end].
    - When ``preserve_outside=False``: returns only the silence-cut segments
      inside [range_start, range_end].
    """
    inside = clip_segments_to_range(
        kept_inside_segments,
        range_start,
        range_end,
        start_key=start_key,
        end_key=end_key,
        min_duration=min_duration,
    )
    if not preserve_outside:
        return inside

    result: list[dict[str, Any]] = []
    if range_start > min_duration:
        result.append({start_key: 0.0, end_key: round(range_start, 4)})
    result.extend(inside)
    if timeline_duration_sec - range_end > min_duration:
        result.append(
            {start_key: round(range_end, 4), end_key: round(timeline_duration_sec, 4)}
        )
    return result


async def fetch_resolve_mark_in_out(bridge: Any, timeout_sec: float = 15.0) -> dict[str, Any]:
    """Fetch Resolve Mark In/Out bounds with transparent fallback for older SilenceCut.lua workers.

    If DaVinci Resolve is still running a pre-upgrade SilenceCut.lua in memory that does not
    recognize ``get_mark_in_out``, automatically falls back to ``get_speed_context`` which
    already returns ``has_mark_in_out``, ``mark_in_sec``, ``mark_out_sec``, and track counts.
    """
    from app.bridge.manager import BridgeExecutionError

    try:
        raw = await bridge.execute_command("get_mark_in_out", {}, timeout_sec=timeout_sec)
    except BridgeExecutionError as exc:
        if "Unsupported bridge action" not in str(exc):
            raise
        raw = await bridge.execute_command("get_speed_context", {}, timeout_sec=timeout_sec)

    if isinstance(raw, dict):
        mi = raw.get("mark_in_sec")
        mo = raw.get("mark_out_sec")
        if raw.get("mark_duration_sec") is None and mi is not None and mo is not None:
            raw = {**raw, "mark_duration_sec": round(max(0.0, float(mo) - float(mi)), 4)}
    return raw
