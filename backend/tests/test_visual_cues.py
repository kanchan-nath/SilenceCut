"""Unit tests for Stage 1 FFmpeg + NumPy visual cue classification and timeline remapping."""

from __future__ import annotations

import numpy as np

from app.core.sfx_planner import plan_sfx_cues
from app.core.sfx_schemas import SfxAsset, SfxPlanRequest, TimeInterval, VisualCue
from app.core.visual_cues import (
    PROXY_HEIGHT,
    PROXY_WIDTH,
    classify_frame_sequence,
    remap_visual_cues_to_timeline,
)


def _blank_frame(value: float = 0.2) -> np.ndarray:
    return np.full((PROXY_HEIGHT, PROXY_WIDTH), value, dtype=np.float32)


def test_classify_detects_scene_cut_ui_popup_flash_and_motion() -> None:
    rng = np.random.default_rng(42)
    base_bg = _blank_frame(0.15)
    frames: list[np.ndarray] = []

    # 0.00s - 1.75s: steady dark desktop background (8 frames at 4 fps)
    for _ in range(8):
        frames.append(base_bg.copy())

    # 2.00s (idx 8): localized crisp UI popup box in top-right (~12% area)
    ui_frame = base_bg.copy()
    ui_frame[10:42, 95:148] = 0.92
    ui_frame[16:22, 102:142] = 0.10  # crisp text-like stripe inside popup
    ui_frame[26:32, 102:138] = 0.10
    for _ in range(8):  # 2.00s - 3.75s
        frames.append(ui_frame.copy())

    # 4.00s (idx 16): full-frame scene cut to textured B-roll (similar mean luma, different pixels)
    scene_b = rng.uniform(0.05, 0.95, size=(PROXY_HEIGHT, PROXY_WIDTH)).astype(np.float32)
    scene_b = scene_b - scene_b.mean() + float(ui_frame.mean())
    scene_b = np.clip(scene_b, 0.0, 1.0)
    for _ in range(8):  # 4.00s - 5.75s
        frames.append(scene_b.copy())

    # 6.00s (idx 24): sudden bright flash / impact frame -> hit
    flash_frame = _blank_frame(0.95)
    for _ in range(8):  # 6.00s - 7.75s
        frames.append(flash_frame.copy())

    # 8.00s - 9.00s: sustained moderate motion across 4 consecutive frames -> zoom_motion / riser
    grad_x = np.linspace(0.0, 1.0, PROXY_WIDTH, dtype=np.float32)[None, :]
    base_wave = np.repeat(0.5 + 0.35 * np.sin(grad_x * 6.0 * np.pi), PROXY_HEIGHT, axis=0)
    frames.append(base_wave.copy())  # idx 32
    for step in range(1, 5):
        shifted = np.roll(base_wave, shift=step * 3, axis=1)
        frames.append(shifted.copy())

    cues = classify_frame_sequence(frames, sample_fps=4.0, scene_threshold=0.30, min_gap_sec=1.0)
    kinds: dict[str, VisualCue] = {}
    for c in cues:
        kinds.setdefault(c.kind, c)

    assert "ui_popup" in kinds
    assert kinds["ui_popup"].suggested_category in ("ui", "pop")
    assert kinds["ui_popup"].timestamp_sec == 2.0

    assert "scene_cut" in kinds
    assert kinds["scene_cut"].suggested_category == "whoosh"
    assert kinds["scene_cut"].timestamp_sec == 4.0

    assert "impact_flash" in kinds
    assert kinds["impact_flash"].suggested_category == "hit"
    assert kinds["impact_flash"].timestamp_sec == 6.0

    assert "zoom_motion" in kinds
    assert kinds["zoom_motion"].suggested_category == "riser"


def test_remap_visual_cues_drops_silence_and_remaps_timeline_clock() -> None:
    # Kept segments: [1.0, 4.0] (3s) and [7.0, 10.0] (3s) -> post-cut timeline is [0.0, 6.0]
    kept = [
        TimeInterval(start_sec=1.0, end_sec=4.0),
        TimeInterval(start_sec=7.0, end_sec=10.0),
    ]
    raw_cues = [
        VisualCue(timestamp_sec=0.5, score=0.7, kind="scene_cut", suggested_category="whoosh"),
        VisualCue(timestamp_sec=2.5, score=0.7, kind="ui_popup", suggested_category="ui"),
        VisualCue(timestamp_sec=5.5, score=0.8, kind="impact_flash", suggested_category="hit"),
        VisualCue(timestamp_sec=8.5, score=0.9, kind="scene_cut", suggested_category="whoosh"),
    ]

    remapped = remap_visual_cues_to_timeline(raw_cues, kept_segments=kept, min_gap_sec=1.0)
    assert len(remapped) == 2

    # 2.5s in [1.0, 4.0] -> 1.5s on cut timeline
    assert remapped[0].timestamp_sec == 1.5
    assert remapped[0].source_timestamp_sec == 2.5
    assert remapped[0].kind == "ui_popup"

    # 8.5s in [7.0, 10.0] -> 3.0 + 1.5 = 4.5s on cut timeline
    assert remapped[1].timestamp_sec == 4.5
    assert remapped[1].source_timestamp_sec == 8.5
    assert remapped[1].kind == "scene_cut"


def test_planner_maps_classified_visual_cues_to_matching_sfx_categories() -> None:
    catalog = [
        SfxAsset(
            id="w1",
            name="whoosh_01",
            category="whoosh",
            source_path="/tmp/w1.wav",
            cached_wav_path="/tmp/cw1.wav",
            sync_mode="peak",
            duration_ms=700,
            trimmed_start_ms=0,
            trimmed_end_ms=700,
            peak_offset_ms=250,
            integrated_lufs=-16.0,
            peak_dbfs=-3.0,
            tags=["whoosh", "transition"],
        ),
        SfxAsset(
            id="u1",
            name="ui_pop_01",
            category="ui",
            source_path="/tmp/u1.wav",
            cached_wav_path="/tmp/cu1.wav",
            sync_mode="start",
            duration_ms=250,
            trimmed_start_ms=0,
            trimmed_end_ms=250,
            peak_offset_ms=0,
            integrated_lufs=-18.0,
            peak_dbfs=-4.0,
            tags=["ui", "pop"],
        ),
        SfxAsset(
            id="h1",
            name="hit_impact_01",
            category="hit",
            source_path="/tmp/h1.wav",
            cached_wav_path="/tmp/ch1.wav",
            sync_mode="start",
            duration_ms=400,
            trimmed_start_ms=0,
            trimmed_end_ms=400,
            peak_offset_ms=0,
            integrated_lufs=-15.0,
            peak_dbfs=-2.0,
            tags=["hit", "impact"],
        ),
        SfxAsset(
            id="r1",
            name="riser_01",
            category="riser",
            source_path="/tmp/r1.wav",
            cached_wav_path="/tmp/cr1.wav",
            sync_mode="peak",
            duration_ms=1200,
            trimmed_start_ms=0,
            trimmed_end_ms=1200,
            peak_offset_ms=900,
            integrated_lufs=-16.0,
            peak_dbfs=-3.0,
            tags=["riser", "motion"],
        ),
    ]
    req = SfxPlanRequest(
        visual_cues=[
            VisualCue(timestamp_sec=2.0, score=0.7, kind="ui_popup", suggested_category="ui", reason="UI popup"),
            VisualCue(timestamp_sec=8.0, score=0.8, kind="impact_flash", suggested_category="hit", reason="Flash"),
            VisualCue(timestamp_sec=14.0, score=0.6, kind="zoom_motion", suggested_category="riser", reason="Zoom"),
            VisualCue(timestamp_sec=20.0, score=0.9, kind="scene_cut", suggested_category="whoosh", reason="Cut"),
        ],
        density="balanced",
        provider="heuristic",
    )
    cues, provider = plan_sfx_cues(req, catalog)
    assert provider == "heuristic"
    assert [c.category for c in cues] == ["ui", "hit", "riser", "whoosh"]
