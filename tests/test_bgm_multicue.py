"""End-to-end automated test suite for SilenceCut Multi-Cue BGM Director, Local Generator, and Mixer."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from app.core.bgm_analyzer import BGM_SAMPLE_RATE, read_stereo_wav_float32
from app.core.bgm_director import (
    generate_cue_sheet_from_srt,
    parse_and_validate_cue_sheet,
    parse_srt_entries,
)
from app.core.bgm_generator import generate_scene_audio, get_available_engines
from app.core.bgm_mixer import (
    compute_ducking_envelope,
    render_multicue_bgm,
)
from app.core.bgm_schemas import (
    BgmCueSheet,
    BgmMixSettings,
    BgmSilenceDrop,
)
from app.core.sfx_schemas import TimeInterval

SAMPLE_SRT = """1
00:00:00,000 --> 00:00:05,500
Most creators ruin their tech videos with loud generic background music.

2
00:00:05,800 --> 00:00:13,000
Why does a 30 second prompt give you a 1 minute track that boosts over your voice?

3
00:00:13,400 --> 00:00:26,000
Let's look at the Python code and FFmpeg architecture that solves this locally on MacBook M2.

4
00:00:26,500 --> 00:00:36,000
Actually, here's the secret: cutting the music completely right before a reveal locks viewers in.

5
00:00:36,500 --> 00:00:45,000
Subscribe if you want the full free open-source SilenceCut update linked below.
"""


def test_srt_parsing_and_narrative_director() -> None:
    entries = parse_srt_entries(SAMPLE_SRT)
    assert len(entries) == 5
    assert entries[0]["start_sec"] == 0.0
    assert abs(entries[-1]["end_sec"] - 45.0) < 0.01

    raw_sheet = generate_cue_sheet_from_srt(
        srt_text=SAMPLE_SRT,
        timeline_duration_sec=45.0,
        video_title="Local AI BGM Engine",
        preset="high_energy_shorts",
    )
    sheet = BgmCueSheet(**raw_sheet)
    assert sheet.timeline_duration_sec == 45.0
    assert len(sheet.scenes) >= 3
    assert sheet.scenes[0].start_sec == 0.0
    assert abs(sheet.scenes[-1].end_sec - 45.0) < 0.05
    assert len(sheet.silence_drops) >= 1
    assert any(24.5 <= d.start_sec <= 26.6 for d in sheet.silence_drops)


def test_cue_sheet_validator_clamps_and_fills_gaps() -> None:
    raw = {
        "timeline_duration_sec": 30.0,
        "scenes": [
            {"id": "s1", "index": 0, "label": "Intro", "mood": "hook_tension", "start_sec": 2.0, "end_sec": 12.0},
            {"id": "s2", "index": 1, "label": "Outro", "mood": "warm_outro", "start_sec": 16.0, "end_sec": 35.0},
        ],
    }
    normalized = parse_and_validate_cue_sheet(raw, timeline_duration_sec=30.0)
    sheet = BgmCueSheet(**normalized)
    assert sheet.scenes[0].start_sec == 0.0
    assert abs(sheet.scenes[-1].end_sec - 30.0) < 0.01
    for prev, nxt in zip(sheet.scenes, sheet.scenes[1:]):
        assert abs(prev.end_sec - nxt.start_sec) < 0.02


def test_breath_gap_anti_pumping_and_silence_drops() -> None:
    sr = 48000
    dur_sec = 10.0
    n_samples = int(dur_sec * sr)
    settings = BgmMixSettings(
        duck_depth_db=8.0,
        min_swell_gap_ms=550,
        duck_attack_ms=40,
        duck_release_ms=200,
        duck_lookahead_ms=50,
    )
    speech = [
        TimeInterval(start_sec=0.5, end_sec=2.0),
        TimeInterval(start_sec=2.25, end_sec=4.0),
        TimeInterval(start_sec=6.0, end_sec=9.0),
    ]
    drops = [
        BgmSilenceDrop(start_sec=7.0, end_sec=8.0, fade_out_ms=100, fade_in_ms=100, reason="Reveal drop"),
    ]
    gain, _ = compute_ducking_envelope(
        num_samples=n_samples,
        sr=sr,
        speech_intervals=speech,
        sfx_timestamps_sec=[],
        settings=settings,
        silence_drops=drops,
    )
    assert gain[int(2.12 * sr)] < 0.50
    assert gain[int(5.5 * sr)] > 0.85
    assert float(np.max(np.abs(gain[int(7.05 * sr) : int(7.95 * sr)]))) == 0.0


def test_procedural_generation_and_multicue_end_to_end(tmp_path: Path) -> None:
    engines = get_available_engines()
    ids = {e["id"] for e in engines}
    assert {"procedural_bed", "stem_library", "stable_audio_3_small", "acestep_mlx"} <= ids
    proc_engine = next(e for e in engines if e["id"] == "procedural_bed")
    assert proc_engine["available"] is True

    raw_sheet = generate_cue_sheet_from_srt(
        srt_text=SAMPLE_SRT,
        timeline_duration_sec=20.0,
        video_title="Quick Smoke",
    )
    sheet = BgmCueSheet(**raw_sheet)

    scenes_dir = tmp_path / "scenes"
    ready_scenes = []
    for scene in sheet.scenes:
        gen = generate_scene_audio(scene.model_dump(), scenes_dir, backend="procedural_bed", pad_tail_sec=1.0)
        wav_path = Path(gen["audio_path"])
        assert wav_path.is_file()
        gen2 = generate_scene_audio(scene.model_dump(), scenes_dir, backend="procedural_bed", pad_tail_sec=1.0)
        assert gen2["cached"] is True
        ready_scenes.append(scene.model_copy(update={"audio_path": str(wav_path)}))

    drops = [BgmSilenceDrop(start_sec=10.0, end_sec=11.0, fade_out_ms=100, fade_in_ms=120, reason="Test drop")]
    out_dir = tmp_path / "render"
    res = render_multicue_bgm(
        scenes=ready_scenes,
        silence_drops=drops,
        out_dir=out_dir,
        timeline_duration_sec=20.0,
        speech_intervals=[TimeInterval(start_sec=0.5, end_sec=8.0), TimeInterval(start_sec=11.5, end_sec=19.0)],
        sfx_timestamps_sec=[9.8],
        settings=BgmMixSettings(vocal_pocket_eq=False),
        dialogue_lufs=-16.0,
        build_preview_mix=False,
    )
    final_wav = Path(str(res["rendered_bgm_path"]))
    assert final_wav.is_file()
    assert abs(float(res["duration_sec"]) - 20.0) < 0.05
    stereo, sr = read_stereo_wav_float32(final_wav)
    assert sr == BGM_SAMPLE_RATE
    drop_slice = stereo[int(10.1 * sr) : int(10.9 * sr)]
    assert float(np.max(np.abs(drop_slice))) < 1e-4
    active_slice = stereo[int(2.0 * sr) : int(6.0 * sr)]
    assert float(np.sqrt(np.mean(active_slice ** 2))) > 1e-3
    assert len(res["markers"]) == len(ready_scenes) + len(drops)
