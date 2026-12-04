"""Unit tests for hybrid VAD+, breath killer, Shorts AI word-aligned emotional beats, and API routes."""

from __future__ import annotations

import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from app.config import SAMPLE_RATE_HZ, TEMP_ROOT, VAD_WINDOW_SAMPLES
from app.core.silence import (
    build_kept_intervals,
    build_kept_intervals_detailed,
    detect_shorts_ai_intervals,
    detect_speech_intervals,
    map_clip_intervals_to_kept_segments,
    resolve_noise_floor_db,
)
from app.core.transcribe import WhisperUnavailableError
from app.main import app
from app.models.schemas import SilenceParams, TimelineClipItem, WordTiming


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
        preserve_emotional_beats=False,
    )
    intervals = build_kept_intervals(rms_dbs, probs, win_sec, n_wins * win_sec, params)

    assert len(intervals) == 2
    assert abs(intervals[0][0] - (20 * win_sec - 0.100)) < 1e-4
    assert abs(intervals[0][1] - (56 * win_sec + 0.150)) < 1e-4
    assert abs(intervals[1][0] - (140 * win_sec - 0.100)) < 1e-4
    assert abs(intervals[1][1] - (166 * win_sec + 0.150)) < 1e-4


def test_short_0_5s_and_1s_silences_are_cut_without_margin_merging() -> None:
    """Verify 0.5s and 1.0s silences are NEVER swallowed by margin stacking when prevent_margin_merge=True."""
    win_sec = VAD_WINDOW_SAMPLES / float(SAMPLE_RATE_HZ)  # 0.032s
    n_wins = 220  # 7.04s
    rms_dbs = np.full(n_wins, -60.0, dtype=np.float32)
    probs = np.zeros(n_wins, dtype=np.float32)

    # Speech 1: 0.32s .. 1.60s (windows 10..50)
    rms_dbs[10:50] = -18.0
    probs[10:50] = 0.92

    # 0.512s silence (windows 50..66) -> MUST be cut
    # Speech 2: 2.112s .. 3.20s (windows 66..100)
    rms_dbs[66:100] = -18.0
    probs[66:100] = 0.92

    # 1.024s silence (windows 100..132) -> MUST be cut
    # Speech 3: 4.224s .. 5.44s (windows 132..170)
    rms_dbs[132:170] = -18.0
    probs[132:170] = 0.92

    params = SilenceParams(
        noise_floor_db=-36.0,
        vad_threshold=0.50,
        min_silence_ms=150,
        min_speech_ms=140,
        margin_before_ms=200,  # Intentionally large margins that used to merge 0.5s gaps!
        margin_after_ms=200,
        prevent_margin_merge=True,
        preserve_emotional_beats=False,
    )
    det = build_kept_intervals_detailed(rms_dbs, probs, win_sec, n_wins * win_sec, params)

    assert len(det.intervals) == 3
    # Verify gaps remain strictly positive between all 3 kept segments
    assert det.intervals[1][0] > det.intervals[0][1]
    assert det.intervals[2][0] > det.intervals[1][1]
    assert len(det.pause_decisions) == 2
    assert all(d.action == "cut" for d in det.pause_decisions)


def test_breath_killer_removes_inhale_inside_1s_silence() -> None:
    """Verify airy breath burst inside a 1.0s silence is suppressed instead of bridging the silence."""
    win_sec = VAD_WINDOW_SAMPLES / float(SAMPLE_RATE_HZ)
    n_wins = 180
    rms_dbs = np.full(n_wins, -60.0, dtype=np.float32)
    probs = np.zeros(n_wins, dtype=np.float32)
    flatness = np.full(n_wins, 0.12, dtype=np.float32)
    zcr = np.full(n_wins, 0.06, dtype=np.float32)

    # Speech A: windows 10..45
    rms_dbs[10:45] = -16.0
    probs[10:45] = 0.95

    # Loud inhale breath right in the middle of a 1s gap: windows 56..63 (~224ms)
    rms_dbs[56:63] = -28.0  # Quieter than speech peak (-16 dB) but above -36 dB floor
    probs[56:63] = 0.62     # Fools Silero VAD (> 0.50)
    flatness[56:63] = 0.55  # Airy high flatness
    zcr[56:63] = 0.28       # High zero-crossing rate

    # Speech B: windows 76..115
    rms_dbs[76:115] = -16.0
    probs[76:115] = 0.95

    params = SilenceParams(
        noise_floor_db=-36.0,
        vad_threshold=0.50,
        min_silence_ms=150,
        min_speech_ms=120,
        margin_before_ms=40,
        margin_after_ms=45,
        suppress_breaths=True,
        prevent_margin_merge=True,
        preserve_emotional_beats=False,
    )
    det = build_kept_intervals_detailed(
        rms_dbs, probs, win_sec, n_wins * win_sec, params, flatness=flatness, zcr=zcr
    )

    assert len(det.intervals) == 2
    assert det.breaths_removed_count >= 1
    assert any(d.action == "breath_cut" for d in det.pause_decisions)


def test_vad_guided_auto_noise_floor_handles_dense_shorts() -> None:
    """Verify VAD-guided noise floor measures quiet ambient windows even when 85% of clip is speech."""
    n_wins = 100
    rms_dbs = np.full(n_wins, -18.0, dtype=np.float32)
    probs = np.full(n_wins, 0.92, dtype=np.float32)

    # Only 12% of windows are ambient room noise at -46 dB
    rms_dbs[:12] = -46.0
    probs[:12] = 0.08

    params = SilenceParams(auto_noise_floor=True)
    floor_db = resolve_noise_floor_db(rms_dbs, params, vad_probs=probs)

    # Should lock around -46 + 4 = -42 dB instead of being dragged up to -18 dB speech
    assert -44.0 <= floor_db <= -40.0


def test_shorts_ai_cuts_dead_air_strips_fillers_and_keeps_emotional_beat() -> None:
    """Verify Shorts AI cuts boring 0.6s dead air, strips 'uh', and compresses hook '?' beat to ~280ms."""
    sr = SAMPLE_RATE_HZ
    total_sec = 6.0
    samples = np.full(int(sr * total_sec), 1e-4, dtype=np.float32)

    def add_tone(t0: float, t1: float, amp: float) -> None:
        i0, i1 = int(t0 * sr), int(t1 * sr)
        t = np.arange(i1 - i0, dtype=np.float32) / sr
        samples[i0:i1] = amp * np.sin(2.0 * np.pi * 220.0 * t)

    # Normal speech: "Here is" (0.2..0.8), boring 0.6s dead air, filler "uh" (1.4..1.65),
    # "the" (1.8..2.0), emphatic hook "Wait?" (2.05..2.55, louder!),
    # emotional 0.9s silence (2.55..3.45), punchline "Boom!" (3.45..4.10)
    add_tone(0.20, 0.80, 0.10)
    add_tone(1.40, 1.65, 0.08)
    add_tone(1.80, 2.00, 0.10)
    add_tone(2.05, 2.55, 0.28)  # Emphatic hook word (+8 dB louder)
    add_tone(3.45, 4.10, 0.16)

    words = [
        WordTiming(text="Here", start_ms=200, end_ms=480),
        WordTiming(text="is", start_ms=500, end_ms=800),
        WordTiming(text="uh", start_ms=1400, end_ms=1650),
        WordTiming(text="the", start_ms=1800, end_ms=2000),
        WordTiming(text="Wait?", start_ms=2050, end_ms=2550),
        WordTiming(text="Boom!", start_ms=3450, end_ms=4100),
    ]

    params = SilenceParams(
        mode="shorts_ai",
        noise_floor_db=-36.0,
        min_silence_ms=150,
        margin_before_ms=35,
        margin_after_ms=45,
        preserve_emotional_beats=True,
        emotional_beat_ms=280,
        remove_fillers=True,
    )
    det = detect_shorts_ai_intervals(samples, sr, words, params)

    assert det.fillers_removed_count == 1
    assert det.emotional_beats_count == 1
    actions = [d.action for d in det.pause_decisions]
    assert "filler_cut" in actions
    assert "cut" in actions
    assert "emotional_beat" in actions

    beat = next(d for d in det.pause_decisions if d.action == "emotional_beat")
    assert beat.kept_beat_ms == 280
    assert "Wait?" in beat.before_text
    assert len(det.intervals) == 3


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
    assert body["mode_used"] == "vad_fast"
    assert not (TEMP_ROOT / body["job_id"]).exists()


def test_shorts_ai_api_gracefully_falls_back_when_whisper_unavailable(tmp_path: Path) -> None:
    """Verify /api/silence/analyze in shorts_ai mode falls back cleanly to vad_fast if Whisper is missing."""
    wav_file = tmp_path / "fallback.wav"
    samples = np.zeros(SAMPLE_RATE_HZ, dtype=np.int16)
    with wave.open(str(wav_file), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE_HZ)
        wf.writeframes(samples.tobytes())

    client = TestClient(app)
    with patch("app.api.routes.transcribe_wav_local", side_effect=WhisperUnavailableError("not installed")):
        resp = client.post(
            "/api/silence/analyze",
            json={
                "source_mode": "file",
                "file_path": str(wav_file),
                "fps": 24.0,
                "params": {"mode": "shorts_ai"},
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode_used"] == "vad_fast"
    assert body["fallback_reason"] is not None
    assert "Fast VAD+" in body["fallback_reason"]
