"""Tests for shared Mark In/Out range scoping utilities."""

import pytest
from pydantic import BaseModel

from app.core.range_scope import (
    RangeScopeMixin,
    clip_segments_to_range,
    filter_cuts_to_range,
    filter_items_by_range,
    preserve_outside_range_segments,
    resolve_effective_range,
)


class _DummyItem(BaseModel):
    id: str
    start_sec: float
    end_sec: float


def test_range_scope_mixin_defaults_to_full_track():
    class Req(RangeScopeMixin):
        track_index: int = 1

    r = Req()
    assert r.use_mark_in_out is False
    assert r.mark_in_sec is None
    assert r.mark_out_sec is None


def test_resolve_effective_range_disabled_returns_none():
    assert resolve_effective_range(False, 10.0, 20.0, 5.0, 15.0) == (None, None)


def test_resolve_effective_range_uses_explicit_over_snapshot():
    start, end = resolve_effective_range(
        True,
        mark_in_sec=12.5,
        mark_out_sec=45.0,
        snapshot_mark_in=5.0,
        snapshot_mark_out=25.0,
        timeline_duration_sec=120.0,
    )
    assert start == pytest.approx(12.5)
    assert end == pytest.approx(45.0)


def test_resolve_effective_range_falls_back_to_snapshot():
    start, end = resolve_effective_range(
        True,
        mark_in_sec=None,
        mark_out_sec=None,
        snapshot_mark_in=10.0,
        snapshot_mark_out=30.0,
        timeline_duration_sec=60.0,
    )
    assert start == pytest.approx(10.0)
    assert end == pytest.approx(30.0)


def test_resolve_effective_range_clamps_to_timeline_bounds():
    start, end = resolve_effective_range(
        True,
        mark_in_sec=-2.0,
        mark_out_sec=999.0,
        timeline_duration_sec=50.0,
    )
    assert start == pytest.approx(0.0)
    assert end == pytest.approx(50.0)


def test_resolve_effective_range_raises_when_missing_or_invalid():
    with pytest.raises(ValueError, match="Mark In"):
        resolve_effective_range(True, None, None)

    with pytest.raises(ValueError, match="greater than"):
        resolve_effective_range(True, 30.0, 20.0)

    with pytest.raises(ValueError, match="greater than"):
        resolve_effective_range(True, 10.0, 10.0)


def test_filter_items_by_range_modes():
    items = [
        {"id": "before", "start_sec": 0.0, "end_sec": 9.0},
        {"id": "straddle_in", "start_sec": 8.0, "end_sec": 15.0},
        {"id": "inside", "start_sec": 12.0, "end_sec": 18.0},
        {"id": "straddle_out", "start_sec": 17.0, "end_sec": 25.0},
        {"id": "after", "start_sec": 25.0, "end_sec": 30.0},
    ]
    overlap = filter_items_by_range(items, 10.0, 20.0, mode="overlap")
    assert [x["id"] for x in overlap] == ["straddle_in", "inside", "straddle_out"]

    contained = filter_items_by_range(items, 10.0, 20.0, mode="contained")
    assert [x["id"] for x in contained] == ["inside"]

    start_in = filter_items_by_range(items, 10.0, 20.0, mode="start_in_range")
    assert [x["id"] for x in start_in] == ["inside", "straddle_out"]

    # None range returns all untouched
    assert len(filter_items_by_range(items, None, None)) == 5


def test_filter_items_by_range_supports_pydantic_models():
    items = [
        _DummyItem(id="a", start_sec=0.0, end_sec=5.0),
        _DummyItem(id="b", start_sec=10.0, end_sec=15.0),
    ]
    res = filter_items_by_range(items, 8.0, 12.0, mode="overlap")
    assert [x.id for x in res] == ["b"]


def test_clip_segments_to_range():
    segs = [
        {"start": 0.0, "end": 5.0},
        {"start": 8.0, "end": 14.0},
        {"start": 16.0, "end": 22.0},
        {"start": 25.0, "end": 30.0},
    ]
    clipped = clip_segments_to_range(segs, 10.0, 20.0)
    assert clipped == [
        {"start": 10.0, "end": 14.0},
        {"start": 16.0, "end": 20.0},
    ]


def test_filter_cuts_to_range():
    cuts = [
        {"time_sec": 5.0},
        {"time_sec": 10.0},
        {"time_sec": 15.0},
        {"time_sec": 20.0},
        {"time_sec": 25.0},
    ]
    filtered = filter_cuts_to_range(cuts, 10.0, 20.0)
    assert [c["time_sec"] for c in filtered] == [10.0, 15.0, 20.0]


def test_preserve_outside_range_segments_splits_and_preserves_before_and_after():
    kept_inside = [
        {"start": 20.0, "end": 25.0},
        {"start": 32.0, "end": 38.0},
    ]
    merged = preserve_outside_range_segments(
        timeline_duration_sec=60.0,
        kept_inside_segments=kept_inside,
        range_start=20.0,
        range_end=40.0,
        preserve_outside=True,
    )
    assert merged == [
        {"start": 0.0, "end": 20.0},
        {"start": 20.0, "end": 25.0},
        {"start": 32.0, "end": 38.0},
        {"start": 40.0, "end": 60.0},
    ]


def test_preserve_outside_range_segments_range_only_mode():
    kept_inside = [
        {"start": 20.0, "end": 25.0},
        {"start": 32.0, "end": 38.0},
    ]
    only = preserve_outside_range_segments(
        timeline_duration_sec=60.0,
        kept_inside_segments=kept_inside,
        range_start=20.0,
        range_end=40.0,
        preserve_outside=False,
    )
    assert only == [
        {"start": 20.0, "end": 25.0},
        {"start": 32.0, "end": 38.0},
    ]


def test_preserve_outside_range_edge_boundaries():
    merged = preserve_outside_range_segments(
        timeline_duration_sec=30.0,
        kept_inside_segments=[{"start": 2.0, "end": 10.0}],
        range_start=0.0,
        range_end=30.0,
        preserve_outside=True,
    )
    assert merged == [{"start": 2.0, "end": 10.0}]
