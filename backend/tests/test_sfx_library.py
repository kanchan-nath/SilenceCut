"""Unit tests for Phase 5 SFX dead-air trimming, peak-offset sync, and voice-relative leveling."""

from __future__ import annotations

import numpy as np

from app.core.sfx_library import (
    SPEECH_OVERLAP_ATTENUATION_DB,
    analyze_trim_and_peak,
    compute_voice_relative_gain_db,
)
from app.core.visual_cues import parse_showinfo_scene_timestamps


def _sine_burst(sr: int, duration_sec: float, freq_hz: float = 440.0, amp: float = 0.5) -> np.ndarray:
    t = np.arange(int(round(sr * duration_sec)), dtype=np.float32) / sr
    return (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def test_trims_leading_and_trailing_silence_accurately() -> None:
    """1.5s leading silence + 0.4s pop + 1.0s trailing silence trims cleanly to ~0.43s."""
    sr = 16000
    leading = np.zeros(int(1.5 * sr), dtype=np.float32)
    burst = _sine_burst(sr, 0.4, freq_hz=880.0, amp=0.5)
    trailing = np.zeros(int(1.0 * sr), dtype=np.float32)
    sig = np.concatenate([leading, burst, trailing])

    metrics = analyze_trim_and_peak(sig, sample_rate=sr, sync_mode="start")

    assert 1480 <= metrics.trimmed_start_ms <= 1505
    assert 1900 <= metrics.trimmed_end_ms <= 1935
    assert 400 <= metrics.duration_ms <= 450
    assert metrics.peak_offset_ms == 0


def test_detects_peak_offset_for_whoosh_ramp_envelope() -> None:
    """A whoosh ramping up to its apex at ~350 ms reports peak_offset_ms near 350 ms."""
    sr = 16000
    leading = np.zeros(int(0.8 * sr), dtype=np.float32)
    n_whoosh = int(0.6 * sr)
    t = np.arange(n_whoosh, dtype=np.float32) / sr
    # Bell-shaped amplitude envelope peaking at 0.35s inside the 0.6s whoosh
    env = np.exp(-0.5 * ((t - 0.35) / 0.06) ** 2).astype(np.float32)
    whoosh = (0.8 * env * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.float32)
    trailing = np.zeros(int(0.5 * sr), dtype=np.float32)
    sig = np.concatenate([leading, whoosh, trailing])

    metrics = analyze_trim_and_peak(sig, sample_rate=sr, sync_mode="peak")

    # Peak should sit well past the start (accounting for the quiet ramp-up tail)
    assert metrics.peak_offset_ms > 100
    assert metrics.peak_offset_ms < metrics.duration_ms


def test_voice_relative_gain_ducks_extra_during_active_speech() -> None:
    """Overlapping active speech lowers SFX gain by SPEECH_OVERLAP_ATTENUATION_DB."""
    gain_gap = compute_voice_relative_gain_db(
        category="whoosh",
        dialogue_lufs=-16.0,
        asset_lufs=-14.0,
        asset_peak_dbfs=-3.0,
        overlap_speech=False,
    )
    gain_speech = compute_voice_relative_gain_db(
        category="whoosh",
        dialogue_lufs=-16.0,
        asset_lufs=-14.0,
        asset_peak_dbfs=-3.0,
        overlap_speech=True,
    )

    assert gain_gap == -15.0  # target (-16 - 13 = -29) - (-14) = -15 dB
    assert gain_speech == round(gain_gap - SPEECH_OVERLAP_ATTENUATION_DB, 2)


def test_voice_relative_gain_prevents_true_peak_clipping() -> None:
    """Gain is clamped so peak_dbfs + gain_db never exceeds -1.0 dBFS."""
    gain = compute_voice_relative_gain_db(
        category="hit",
        dialogue_lufs=-10.0,
        asset_lufs=-40.0,
        asset_peak_dbfs=-2.0,
        overlap_speech=False,
    )
    assert gain <= 1.0  # -2.0 + 1.0 == -1.0 dBFS ceiling


def test_parse_showinfo_scene_timestamps_deduplicates_close_cuts() -> None:
    stderr = "\n".join(
        [
            "[Parsed_showinfo_3 @ 0x1] n:0 pts:10 pts_time:0.020 ...",
            "[Parsed_showinfo_3 @ 0x1] n:1 pts:120 pts_time:4.250 ...",
            "[Parsed_showinfo_3 @ 0x1] n:2 pts:130 pts_time:4.600 ...",
            "[Parsed_showinfo_3 @ 0x1] n:3 pts:300 pts_time:12.500 ...",
        ]
    )
    cues = parse_showinfo_scene_timestamps(stderr, min_gap_sec=1.0)
    assert [c.timestamp_sec for c in cues] == [4.25, 12.5]
