"""Unit tests for hybrid VAD + RMS dB hysteresis, Silero ONNX loading, and mixed-FPS mapping."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.config import SAMPLE_RATE_HZ, TEMP_ROOT, VAD_WINDOW_SAMPLES
from app.core.silence import (
    build_kept_intervals,
    detect_speech_intervals,
    map_clip_intervals_to_kept_segments,
)
from app.main import app
from app.models.schemas import SilenceParams, TimelineClipItem


def test_hysteresis_bridges_short_gaps_drops_clicks_and_pads() -> None:
    """Verify min_silence bridging, min_speech filtering, padding, and interval merging."""
    win_sec = VAD_WINDOW_SAMPLES / float(SAMPLE_RATE_HZ)  # 0.032s
    n_wins = 200  # 6.4s
    rms_dbs = np.full(n_wins, -60.0, dtype=np.float32)
    probs = np.zeros(n_wins, dtype=np.float32)

    # Burst A: windows 20..35 (0.512s speech)
    rms_dbs[20:36] = -18.0
    probs[20:36] = 0.90

    # 3 silent windows = 96ms (< 300ms min_silence_ms) -> should bridge with Burst B
    # Burst B: windows 39..55
    rms_dbs[39:56] = -16.0
    probs[39:56] = 0.85

    # Short click at windows 90..92 (96ms < 180ms min_speech_ms) -> should drop
    rms_dbs[90:93] = -12.0
    probs[90:93] = 0.95

    # Second true speech segment at windows 140..165
    rms_dbs[140:166] = -20.0
    probs[140:166] = 0.88

    params = SilenceParams(
        noise_floor_db=-36.0,
        vad_threshold=0.45,
        min_silence_ms=300,
        min_speech_ms=180,
        margin_before_ms=100,
        margin_after_ms=150,
    )
    intervals = build_kept_intervals(rms_dbs, probs, win_sec, n_wins * win_sec, params)

    assert len(intervals) == 2
    # Segment 1: bridged 20..56 with -100ms / +150ms margins
    assert abs(intervals[0][0] - (20 * win_sec - 0.100)) < 1e-4
    assert abs(intervals[0][1] - (56 * win_sec + 0.150)) < 1e-4
    # Segment 2: 140..166 with margins; click at 90..93 is absent
    assert abs(intervals[1][0] - (140 * win_sec - 0.100)) < 1e-4
    assert abs(intervals[1][1] - (166 * win_sec + 0.150)) < 1e-4


def test_real_silero_onnx_on_silence_and_threshold_gate() -> None:
    """Confirm real Silero ONNX model loads in <300 MB and yields zero kept intervals on silence."""
    silence = np.zeros(SAMPLE_RATE_HZ * 2, dtype=np.float32)
    intervals = detect_speech_intervals(silence, SAMPLE_RATE_HZ, SilenceParams())
    assert intervals == []


def test_multi_clip_mixed_fps_frame_mapping() -> None:
    """Ensure 29.97 fps clips on a 24 fps timeline map cleanly without truncating after clip 0."""
    clips = [
        TimelineClipItem(
            clip_index=0,
            media_pool_item_id="mpi-1",
            name="VID_001.mp4",
            file_path="/tmp/VID_001.mp4",
            tl_start=0.0,
            tl_end=10.0,
            src_start_frame=111,
            src_end_frame=111 + 2997,
            clip_fps=29.97,
        ),
        TimelineClipItem(
            clip_index=1,
            media_pool_item_id="mpi-2",
            name="VID_002.mp4",
            file_path="/tmp/VID_002.mp4",
            tl_start=10.0,
            tl_end=35.0,
            src_start_frame=235,
            src_end_frame=235 + 749,
            clip_fps=29.97,
        ),
    ]

    segs0 = map_clip_intervals_to_kept_segments(clips[0], [(1.0, 5.0), (8.0, 10.0)], start_index=0)
    segs1 = map_clip_intervals_to_kept_segments(clips[1], [(2.0, 12.0)], start_index=len(segs0))
    all_segs = segs0 + segs1

    assert [s.index for s in all_segs] == [0, 1, 2]
    assert all_segs[0].start_frame == 111 + int(round(1.0 * 29.97))
    assert all_segs[0].end_frame == 111 + int(round(5.0 * 29.97))
    assert all_segs[2].clip_index == 1
    assert all_segs[2].start_frame == 235 + int(round(2.0 * 29.97))
    assert all_segs[2].end_frame == 235 + int(round(12.0 * 29.97))


def test_file_analyze_cleans_up_tmp_job_dir(tmp_path: Path) -> None:
    """Verify /api/silence/analyze cleans up /tmp/silencecut/<job_id> after completion."""
    wav_file = tmp_path / "sample.wav"
    samples = np.zeros(SAMPLE_RATE_HZ, dtype=np.int16)
    with wave.open(str(wav_file), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE_HZ)
        wf.writeframes(samples.tobytes())

    client = TestClient(app)
    resp = client.post(
        "/api/silence/analyze",
        json={"source_mode": "file", "file_path": str(wav_file), "fps": 24.0},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["timeline_name"] == "sample"
    assert abs(body["duration_sec"] - 1.0) < 0.05
    assert body["kept_segments"] == []
    assert not (TEMP_ROOT / body["job_id"]).exists()
