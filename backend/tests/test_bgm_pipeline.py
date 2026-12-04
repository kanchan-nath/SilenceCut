"""Comprehensive unit and API integration tests for Phase 6 (Tab 4) Auto-BGM."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.bgm_analyzer import (
    BGM_SAMPLE_RATE,
    analyze_bgm_track,
    read_stereo_wav_float32,
    write_stereo_wav,
)
from app.core.bgm_arranger import detect_video_anchors, plan_bgm_arrangement
from app.core.bgm_mixer import (
    compute_ducking_envelope,
    level_bgm_chunks,
    render_synced_bgm,
    splice_arranged_bgm,
)
from app.core.bgm_schemas import BgmAnchorInput, BgmMixSettings
from app.core.sfx_schemas import TimeInterval
from app.main import app


def _make_synthetic_dynamic_bgm(
    path: Path,
    sr: int = BGM_SAMPLE_RATE,
    bpm: float = 120.0,
    duration_sec: float = 16.0,
) -> Path:
    """Create a deterministic stereo WAV with 120 BPM pulses:
    0-4s quiet non-peak intro, 4-8s loud peak drop, 8-12s quiet breakdown, 12-16s loud peak.
    """
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)

    # Harmonic musical bed
    bed = 0.25 * np.sin(2.0 * math.pi * 220.0 * t) + 0.15 * np.sin(2.0 * math.pi * 440.0 * t)

    # Percussive beat clicks at exact BPM (every 0.5s for 120 BPM)
    beat_period = 60.0 / bpm
    pulses = np.zeros(n, dtype=np.float32)
    beat_t = 0.0
    click_len = int(0.03 * sr)
    click_env = np.exp(-np.linspace(0.0, 6.0, click_len, dtype=np.float32))
    click_tone = np.sin(2.0 * math.pi * 120.0 * np.arange(click_len, dtype=np.float32) / sr) * click_env
    while beat_t < duration_sec - 0.05:
        idx = int(round(beat_t * sr))
        end = min(n, idx + click_len)
        pulses[idx:end] += 0.65 * click_tone[: end - idx]
        beat_t += beat_period

    # Section amplitude envelope: low (0-4s), high (4-8s), low (8-12s), high (12-16s)
    env = np.full(n, 0.18, dtype=np.float32)
    env[(t >= 4.0) & (t < 8.0)] = 0.90
    env[(t >= 12.0) & (t < 16.0)] = 0.92

    mono = (bed + pulses) * env
    stereo = np.stack([mono, mono * 0.96], axis=1)
    return write_stereo_wav(path, stereo, sample_rate=sr, bit_depth=16)


def _make_synthetic_dialogue(path: Path, duration_sec: float = 12.0, sr: int = BGM_SAMPLE_RATE) -> Path:
    """Create a synthetic voiceover WAV speaking on [0.5-3.5s] and [6.0-10.5s]."""
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    voice = np.zeros(n, dtype=np.float32)
    mask = ((t >= 0.5) & (t <= 3.5)) | ((t >= 6.0) & (t <= 10.5))
    voice[mask] = 0.25 * np.sin(2.0 * math.pi * 180.0 * t[mask]) + 0.12 * np.sin(
        2.0 * math.pi * 1600.0 * t[mask]
    )
    stereo = np.stack([voice, voice], axis=1)
    return write_stereo_wav(path, stereo, sample_rate=sr, bit_depth=16)


def test_analyze_bgm_detects_beats_and_peak_sections(tmp_path: Path) -> None:
    wav = _make_synthetic_dynamic_bgm(tmp_path / "dynamic_120bpm.wav", bpm=120.0, duration_sec=16.0)
    res = analyze_bgm_track(wav)

    assert res.duration_sec == pytest.approx(16.0, abs=0.05)
    assert res.sample_rate == BGM_SAMPLE_RATE
    # Autocorrelation should detect 120 BPM (or half/double harmonic within bounds)
    assert (112.0 <= res.bpm <= 128.0) or (58.0 <= res.bpm <= 66.0)
    assert len(res.beats_sec) >= 12
    assert len(res.bars_sec) >= 3
    assert len(res.energy_curve) >= 60

    kinds = {s.kind for s in res.sections}
    assert "peak" in kinds
    assert "non_peak" in kinds
    assert 0.15 <= res.peak_ratio <= 0.85


def test_detect_video_anchors_prioritizes_manual_and_deduplicates() -> None:
    anchors = detect_video_anchors(
        timeline_duration_sec=30.0,
        speech_intervals=[
            TimeInterval(start_sec=0.0, end_sec=4.0),
            TimeInterval(start_sec=6.2, end_sec=15.0),
            TimeInterval(start_sec=18.0, end_sec=28.0),
        ],
        sfx_timestamps_sec=[4.5, 16.0],
        manual_anchors=[BgmAnchorInput(timestamp_sec=5.0, kind="manual_peak", label="Custom Drop")],
    )
    # 4.0 (gap), 4.5 (sfx), 5.0 (manual) are within 4s -> manual_peak wins
    assert any(a.kind == "manual_peak" and a.timestamp_sec == 5.0 for a in anchors)
    # All kept anchors must be at least 4s apart
    for i in range(len(anchors) - 1):
        assert anchors[i + 1].timestamp_sec - anchors[i].timestamp_sec >= 4.0


def test_plan_bgm_arrangement_aligns_peaks_and_fills_full_timeline(tmp_path: Path) -> None:
    wav = _make_synthetic_dynamic_bgm(tmp_path / "track.wav", duration_sec=16.0)
    analysis = analyze_bgm_track(wav)

    speech = [
        TimeInterval(start_sec=0.0, end_sec=5.0),
        TimeInterval(start_sec=7.5, end_sec=18.0),
        TimeInterval(start_sec=21.0, end_sec=27.0),
    ]
    segments, sync_anchors, energy_tl, duck_curve, markers = plan_bgm_arrangement(
        analysis=analysis,
        timeline_duration_sec=28.0,  # Longer than 16s source -> must loop cleanly
        speech_intervals=speech,
        sfx_timestamps_sec=[5.2, 18.5],
        manual_anchors=[],
        settings=BgmMixSettings(preset="dynamic_youtube", peak_sync_enabled=True),
        timeline_fps=24.0,
    )

    assert len(segments) >= 2
    assert segments[0].timeline_start_sec == 0.0
    assert segments[-1].timeline_end_sec == pytest.approx(28.0, abs=0.1)
    assert len(sync_anchors) >= 1
    assert any(seg.section_kind == "peak" for seg in segments)
    assert len(energy_tl) == len(duck_curve)
    assert len(markers) >= 1


def test_plan_bgm_flat_lofi_disables_peak_splicing(tmp_path: Path) -> None:
    wav = _make_synthetic_dynamic_bgm(tmp_path / "lofi.wav", duration_sec=12.0)
    analysis = analyze_bgm_track(wav)

    segments, sync_anchors, _, _, _ = plan_bgm_arrangement(
        analysis=analysis,
        timeline_duration_sec=20.0,
        speech_intervals=[TimeInterval(start_sec=0.5, end_sec=4.0)],
        sfx_timestamps_sec=[4.5],
        manual_anchors=[],
        settings=BgmMixSettings(preset="flat_lofi", peak_sync_enabled=False),
    )

    assert len(sync_anchors) == 0
    assert all(seg.section_kind == "non_peak" for seg in segments)
    assert segments[-1].timeline_end_sec == pytest.approx(20.0, abs=0.1)


def test_splice_arranged_bgm_exact_length_and_no_clipping(tmp_path: Path) -> None:
    wav = _make_synthetic_dynamic_bgm(tmp_path / "src.wav", duration_sec=12.0)
    analysis = analyze_bgm_track(wav)
    stereo, sr = read_stereo_wav_float32(wav)

    segments, _, _, _, _ = plan_bgm_arrangement(
        analysis=analysis,
        timeline_duration_sec=15.0,
        speech_intervals=[TimeInterval(start_sec=0.0, end_sec=4.0)],
        sfx_timestamps_sec=[4.2],
        manual_anchors=[],
        settings=BgmMixSettings(),
    )
    spliced = splice_arranged_bgm(
        stereo_pcm=stereo,
        sr=sr,
        segments=segments,
        timeline_duration_sec=15.0,
        intro_fade_sec=0.25,
        outro_fade_sec=1.5,
    )

    assert spliced.shape == (int(round(15.0 * sr)), 2)
    assert not np.isnan(spliced).any()
    assert float(np.max(np.abs(spliced))) <= 1.0
    # Outro tail should fade cleanly toward silence
    assert float(np.mean(np.abs(spliced[-sr // 4 :]))) < float(np.mean(np.abs(spliced[sr * 5 : sr * 6])))


def test_compute_ducking_envelope_ducks_speech_and_sfx() -> None:
    sr = 48000
    dur_sec = 10.0
    n = int(dur_sec * sr)
    settings = BgmMixSettings(
        duck_depth_db=10.0,
        duck_attack_ms=40,
        duck_release_ms=300,
        duck_lookahead_ms=80,
        sfx_duck_enabled=True,
        sfx_duck_db=4.0,
    )
    gain, speech_blend = compute_ducking_envelope(
        num_samples=n,
        sr=sr,
        speech_intervals=[TimeInterval(start_sec=2.0, end_sec=5.0)],
        sfx_timestamps_sec=[7.5],
        settings=settings,
    )

    assert gain.shape == (n,)
    assert speech_blend.shape == (n,)

    pause_gain = float(np.mean(gain[int(0.2 * sr) : int(1.0 * sr)]))
    speech_gain = float(np.mean(gain[int(2.5 * sr) : int(4.5 * sr)]))
    sfx_gain = float(gain[int(7.5 * sr)])

    # Speech must be significantly quieter than pause (~ -10 dB => ~0.316x)
    assert speech_gain < pause_gain * 0.45
    # Lookahead means ducking begins slightly before 2.0s
    assert float(gain[int(1.96 * sr)]) < pause_gain * 0.95
    # SFX hit at 7.5s adds an extra dip below pause level
    assert sfx_gain < pause_gain * 0.75


def test_render_synced_bgm_end_to_end_louder_in_pauses(tmp_path: Path) -> None:
    bgm_wav = _make_synthetic_dynamic_bgm(tmp_path / "bgm.wav", duration_sec=12.0)
    dialogue_wav = _make_synthetic_dialogue(tmp_path / "dialogue.wav", duration_sec=12.0)
    analysis = analyze_bgm_track(bgm_wav)

    speech = [
        TimeInterval(start_sec=0.5, end_sec=3.5),
        TimeInterval(start_sec=6.0, end_sec=10.5),
    ]
    segments, _, _, _, _ = plan_bgm_arrangement(
        analysis=analysis,
        timeline_duration_sec=12.0,
        speech_intervals=speech,
        sfx_timestamps_sec=[4.5],
        manual_anchors=[],
        settings=BgmMixSettings(preset="flat_lofi", peak_sync_enabled=False, duck_depth_db=12.0),
    )

    res = render_synced_bgm(
        raw_wav_path=bgm_wav,
        out_dir=tmp_path / "out",
        segments=segments,
        timeline_duration_sec=12.0,
        speech_intervals=speech,
        sfx_timestamps_sec=[],
        settings=BgmMixSettings(
            preset="flat_lofi",
            peak_sync_enabled=False,
            duck_depth_db=12.0,
            outro_fade_sec=0.5,
        ),
        dialogue_wav_path=dialogue_wav,
        build_preview_mix=True,
    )

    out_bgm = Path(str(res["rendered_bgm_path"]))
    assert out_bgm.is_file()
    assert res["preview_mix_path"] is not None
    assert Path(str(res["preview_mix_path"])).is_file()

    rendered, sr = read_stereo_wav_float32(out_bgm)
    assert sr == BGM_SAMPLE_RATE
    # Ceiling check (<= -1.4 dBTP)
    assert float(np.max(np.abs(rendered))) <= 0.86

    # During pause [4.0s-5.5s] BGM should be noticeably louder than during speech [1.5s-3.0s]
    speech_rms = float(np.sqrt(np.mean(rendered[int(1.5 * sr) : int(3.0 * sr)] ** 2)))
    pause_rms = float(np.sqrt(np.mean(rendered[int(4.2 * sr) : int(5.4 * sr)] ** 2)))
    assert pause_rms > speech_rms * 1.8


def test_bgm_api_endpoints_upload_plan_render_and_stream(tmp_path: Path) -> None:
    bgm_wav = _make_synthetic_dynamic_bgm(tmp_path / "api_bgm.wav", duration_sec=12.0)
    client = TestClient(app)

    # 1. Upload & analyze
    with bgm_wav.open("rb") as f:
        up_res = client.post(
            "/api/bgm/upload",
            files={"file": ("api_bgm.wav", f, "audio/wav")},
            data={"job_id": "test_bgm_api_job"},
        )
    assert up_res.status_code == 200, up_res.text
    up = up_res.json()
    assert up["job_id"] == "test_bgm_api_job"
    assert up["bpm"] > 50.0
    assert len(up["sections"]) >= 1

    # 2. Plan arrangement
    plan_res = client.post(
        "/api/bgm/plan",
        json={
            "job_id": up["job_id"],
            "bgm_id": up["bgm_id"],
            "raw_wav_path": up["raw_wav_path"],
            "timeline_duration_sec": 14.0,
            "speech_intervals": [
                {"start_sec": 0.5, "end_sec": 4.0},
                {"start_sec": 6.5, "end_sec": 12.0},
            ],
            "sfx_timestamps_sec": [4.2],
            "manual_anchors": [],
            "timeline_fps": 24.0,
        },
    )
    assert plan_res.status_code == 200, plan_res.text
    plan = plan_res.json()
    assert len(plan["segments"]) >= 1
    assert len(plan["duck_gain_db_curve"]) > 10

    # 3. Render (without Resolve dispatch)
    render_res = client.post(
        "/api/bgm/render",
        json={
            "job_id": up["job_id"],
            "bgm_id": up["bgm_id"],
            "raw_wav_path": up["raw_wav_path"],
            "timeline_duration_sec": 14.0,
            "segments": plan["segments"],
            "speech_intervals": [
                {"start_sec": 0.5, "end_sec": 4.0},
                {"start_sec": 6.5, "end_sec": 12.0},
            ],
            "sfx_timestamps_sec": [4.2],
            "track_index": 4,
            "markers": plan["markers"],
            "dispatch_to_resolve": False,
        },
    )
    assert render_res.status_code == 200, render_res.text
    rendered = render_res.json()
    assert rendered["dispatched"] is False
    assert rendered["resolve_payload"]["trackIndex"] == 4
    assert rendered["resolve_payload"]["binName"] == "SilenceCut_BGM"
    assert Path(rendered["rendered_bgm_path"]).is_file()

    # 4. Stream rendered audio
    stream_res = client.get(f"/api/bgm/audio/{up['job_id']}/arranged_bgm")
    assert stream_res.status_code == 200
    assert stream_res.headers["content-type"].startswith("audio/wav")
    assert len(stream_res.content) > 1000


def test_level_bgm_chunks_flattens_20db_quiet_loud_swings() -> None:
    """Chunk leveling must flatten a 20 dB quiet/loud/quiet/loud track to within 2.2 dB."""
    sr = BGM_SAMPLE_RATE
    dur_sec = 16.0
    n = int(dur_sec * sr)
    t = np.arange(n, dtype=np.float32) / float(sr)
    tone = np.sin(2.0 * math.pi * 220.0 * t) + 0.5 * np.sin(2.0 * math.pi * 440.0 * t)

    # Massive 20 dB volume swings: 0-4s quiet, 4-8s loud, 8-12s quiet, 12-16s loud
    env = np.full(n, 0.05, dtype=np.float32)
    env[(t >= 4.0) & (t < 8.0)] = 0.50
    env[(t >= 12.0) & (t < 16.0)] = 0.50
    stereo = np.stack([tone * env, tone * env], axis=1)

    leveled = level_bgm_chunks(stereo, sr=sr, chunk_sec=2.0, target_rms_dbfs=-18.0)

    section_rms_db = []
    for s0, s1 in [(1.0, 3.0), (5.0, 7.0), (9.0, 11.0), (13.0, 15.0)]:
        seg = leveled[int(s0 * sr) : int(s1 * sr)]
        rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        section_rms_db.append(20.0 * math.log10(rms))

    spread_db = max(section_rms_db) - min(section_rms_db)
    assert spread_db <= 2.2, f"Expected consistent volume within 2.2 dB, got {spread_db:.2f} dB ({section_rms_db})"


def test_render_synced_bgm_exact_timeline_duration_and_consistent_voiceover_swing(
    tmp_path: Path,
) -> None:
    """Rendered BGM must match exact timeline length (no overhang), stay uniform across
    loud/quiet source chunks during speech, and gently swell during pauses.
    """
    bgm_wav = _make_synthetic_dynamic_bgm(tmp_path / "uneven.wav", duration_sec=16.0)
    analysis = analyze_bgm_track(bgm_wav)

    target_dur = 13.75
    speech = [
        TimeInterval(start_sec=0.5, end_sec=3.5),
        TimeInterval(start_sec=5.5, end_sec=8.5),
        TimeInterval(start_sec=10.5, end_sec=13.0),
    ]
    segments, _, _, _, _ = plan_bgm_arrangement(
        analysis=analysis,
        timeline_duration_sec=target_dur,
        speech_intervals=speech,
        sfx_timestamps_sec=[],
        manual_anchors=[],
        settings=BgmMixSettings(
            preset="dynamic_youtube",
            peak_sync_enabled=False,
            chunk_leveling_enabled=True,
            duck_depth_db=6.0,
            outro_fade_sec=0.6,
        ),
    )

    res = render_synced_bgm(
        raw_wav_path=bgm_wav,
        out_dir=tmp_path / "out_exact",
        segments=segments,
        timeline_duration_sec=target_dur,
        speech_intervals=speech,
        sfx_timestamps_sec=[],
        settings=BgmMixSettings(
            preset="dynamic_youtube",
            peak_sync_enabled=False,
            chunk_leveling_enabled=True,
            duck_depth_db=6.0,
            outro_fade_sec=0.6,
        ),
        build_preview_mix=False,
    )

    assert res["duration_sec"] == pytest.approx(target_dur, abs=0.01)
    rendered, sr = read_stereo_wav_float32(Path(str(res["rendered_bgm_path"])))
    assert rendered.shape[0] == int(round(target_dur * sr))

    # Speech window 1 (quiet source) vs Speech window 2 (loud source) should have consistent volume
    sp1 = float(np.sqrt(np.mean(rendered[int(1.2 * sr) : int(2.8 * sr)] ** 2) + 1e-12))
    sp2 = float(np.sqrt(np.mean(rendered[int(6.2 * sr) : int(7.8 * sr)] ** 2) + 1e-12))
    diff_db = abs(20.0 * math.log10(sp1 / sp2))
    assert diff_db <= 2.5, f"Speech BGM loudness jumped by {diff_db:.2f} dB across quiet/loud source chunks"

    # Pause window [4.0s-5.0s] should gently swell above speech ("swing" with voiceover)
    pause = float(np.sqrt(np.mean(rendered[int(4.1 * sr) : int(5.0 * sr)] ** 2) + 1e-12))
    assert pause > max(sp1, sp2) * 1.25
