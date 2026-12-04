"""Unit tests for Phase 5 Auto-SFX cue planner, cooldown guardrails, and A2/A3 track sync."""

from __future__ import annotations

from app.core.sfx_planner import (
    RawCandidateCue,
    apply_editorial_guardrails_and_sync,
    compute_synced_record_frame,
    parse_llm_json_candidates,
    plan_sfx_cues,
)
from app.core.sfx_schemas import (
    SfxAsset,
    SfxPlanRequest,
    TimeInterval,
    VisualCue,
    WordTimestampInput,
)


def _sample_catalog() -> list[SfxAsset]:
    return [
        SfxAsset(
            id="whoosh_a",
            name="whoosh_fast_01",
            category="whoosh",
            source_path="/tmp/whoosh_fast_01.wav",
            cached_wav_path="/tmp/cache_whoosh_a.wav",
            sync_mode="peak",
            duration_ms=800,
            trimmed_start_ms=100,
            trimmed_end_ms=900,
            peak_offset_ms=300,
            integrated_lufs=-15.0,
            peak_dbfs=-2.0,
            tags=["whoosh", "fast", "transition"],
        ),
        SfxAsset(
            id="whoosh_b",
            name="whoosh_soft_02",
            category="whoosh",
            source_path="/tmp/whoosh_soft_02.wav",
            cached_wav_path="/tmp/cache_whoosh_b.wav",
            sync_mode="peak",
            duration_ms=750,
            trimmed_start_ms=50,
            trimmed_end_ms=800,
            peak_offset_ms=250,
            integrated_lufs=-16.0,
            peak_dbfs=-3.0,
            tags=["whoosh", "soft", "transition"],
        ),
        SfxAsset(
            id="pop_a",
            name="pop_subtle_01",
            category="pop",
            source_path="/tmp/pop_subtle_01.wav",
            cached_wav_path="/tmp/cache_pop_a.wav",
            sync_mode="start",
            duration_ms=300,
            trimmed_start_ms=0,
            trimmed_end_ms=300,
            peak_offset_ms=0,
            integrated_lufs=-18.0,
            peak_dbfs=-4.0,
            tags=["pop", "subtle"],
        ),
    ]


def test_peak_offset_frame_sync_places_whoosh_apex_on_target_frame() -> None:
    """At 24 fps, target 10.0s with 250ms peak_offset starts 6 frames earlier."""
    frame = compute_synced_record_frame(
        timestamp_sec=10.0,
        peak_offset_ms=250,
        timeline_fps=24.0,
        timeline_start_frame=86400,
    )
    assert frame == 86400 + int(round(9.75 * 24.0))


def test_cooldown_keeps_highest_priority_and_rotates_assets() -> None:
    catalog = _sample_catalog()
    candidates = [
        RawCandidateCue(timestamp_sec=5.0, category="pop", reason="word", priority=1),
        RawCandidateCue(timestamp_sec=6.2, category="whoosh", reason="cut", priority=3),
        RawCandidateCue(timestamp_sec=14.0, category="whoosh", reason="cut 2", priority=3),
    ]
    cues = apply_editorial_guardrails_and_sync(
        candidates=candidates,
        catalog=catalog,
        speech_intervals=[TimeInterval(start_sec=0.0, end_sec=4.0)],
        timeline_fps=24.0,
        timeline_start_frame=86400,
        dialogue_lufs=-16.0,
        density="balanced",
    )

    assert len(cues) == 2
    assert cues[0].timestamp_sec == 6.2
    assert cues[1].timestamp_sec == 14.0
    # Variety rotation should pick different whoosh files back-to-back
    assert cues[0].asset_id != cues[1].asset_id


def test_track_alternation_spills_overlapping_sfx_to_a3() -> None:
    """Two long SFX cues close enough to overlap tails must alternate between A2 and A3."""
    long_whoosh = SfxAsset(
        id="long_w",
        name="long_whoosh",
        category="whoosh",
        source_path="/tmp/long.wav",
        cached_wav_path="/tmp/cache_long.wav",
        sync_mode="start",
        duration_ms=4000,
        trimmed_start_ms=0,
        trimmed_end_ms=4000,
        peak_offset_ms=0,
        integrated_lufs=-16.0,
        peak_dbfs=-3.0,
        tags=["whoosh"],
    )
    candidates = [
        RawCandidateCue(timestamp_sec=2.0, category="whoosh", reason="first", priority=3),
        RawCandidateCue(timestamp_sec=5.0, category="whoosh", reason="second", priority=3),
    ]
    cues = apply_editorial_guardrails_and_sync(
        candidates=candidates,
        catalog=[long_whoosh],
        speech_intervals=[],
        timeline_fps=24.0,
        timeline_start_frame=86400,
        dialogue_lufs=-16.0,
        density="energetic",  # 2.5s cooldown allows 2.0s and 5.0s
    )

    assert len(cues) == 2
    assert cues[0].track_index == 2
    assert cues[1].track_index == 3


def test_plan_sfx_cues_heuristic_ducks_when_overlapping_speech() -> None:
    catalog = _sample_catalog()
    req = SfxPlanRequest(
        words=[
            WordTimestampInput(word="First", start_sec=3.0, end_sec=3.4),
            WordTimestampInput(word="Second", start_sec=12.0, end_sec=12.5),
        ],
        visual_cues=[VisualCue(timestamp_sec=12.0, score=0.8, kind="scene_cut")],
        speech_intervals=[TimeInterval(start_sec=2.5, end_sec=4.0)],
        timeline_fps=24.0,
        timeline_start_frame=86400,
        dialogue_lufs=-16.0,
        density="balanced",
        provider="heuristic",
    )
    cues, provider = plan_sfx_cues(req, catalog)
    assert provider == "heuristic"
    assert len(cues) == 2
    assert cues[0].overlap_speech is True
    assert cues[1].overlap_speech is False
    assert cues[0].target_gain_db < cues[1].target_gain_db


def test_parse_llm_json_candidates_handles_markdown_fences() -> None:
    raw = """```json
    [
      {"timestamp_sec": 4.2, "category": "whoosh", "reason": "fast cut", "tags": ["fast"]},
      {"timestamp_sec": 9.5, "category": "invalid_cat", "reason": "ignored"}
    ]
    ```"""
    parsed = parse_llm_json_candidates(raw)
    assert len(parsed) == 1
    assert parsed[0].timestamp_sec == 4.2
    assert parsed[0].category == "whoosh"
