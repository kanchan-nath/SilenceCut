"""Unit and API tests for Step 13: Final Audio Master (duplicated-timeline in-place mastering)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.bridge.manager import bridge_manager
from app.core.audio_master_engine import (
    MASTER_SAMPLE_RATE,
    analyze_tracks_from_snapshot,
    classify_track_role,
    measure_stereo_loudness,
    render_audio_master,
)
from app.core.audio_master_schemas import (
    AudioMasterClipInfo,
    AudioMasterClipOverride,
    AudioMasterMixSettings,
)
from app.core.bgm_analyzer import read_stereo_wav_float32, write_stereo_wav
from app.main import app


def _make_sine_wav(
    path: Path,
    duration_sec: float,
    dbfs_rms: float,
    freq_hz: float = 440.0,
    sr: int = MASTER_SAMPLE_RATE,
) -> Path:
    """Create a stereo sine WAV with known RMS amplitude."""
    n = max(1, int(round(duration_sec * sr)))
    t = np.arange(n, dtype=np.float32) / float(sr)
    amp = min(0.98, float((10.0 ** (dbfs_rms / 20.0)) * math.sqrt(2.0)))
    wave = (amp * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32)
    stereo = np.stack([wave, wave], axis=1)
    return write_stereo_wav(path, stereo, sample_rate=sr, bit_depth=16)


def test_a1_locked_as_untouched_voiceover_anchor_and_a2_leveled_relative(tmp_path: Path) -> None:
    """Track A1 is always locked as untouched Voiceover; A2+ tracks level relative to A1's real LUFS."""
    vo_wav = _make_sine_wav(tmp_path / "bgm_named_but_on_a1.wav", 2.0, -16.0, freq_hz=320.0)
    sfx_quiet = _make_sine_wav(tmp_path / "whoosh_quiet.wav", 1.0, -30.0, freq_hz=600.0)
    sfx_loud = _make_sine_wav(tmp_path / "whoosh_loud.wav", 1.0, -8.0, freq_hz=700.0)

    snapshot = {
        "project_name": "AnchorProj",
        "timeline_name": "MainTL",
        "timeline_fps": 24.0,
        "audio_track_count": 2,
        "tracks": [
            {
                "track_index": 1,
                "track_name": "Audio 1",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "bgm_named_but_on_a1.wav",
                        "file_path": str(vo_wav),
                        "tl_start": 0.0,
                        "tl_end": 2.0,
                        "tl_start_frame": 0,
                        "tl_end_frame": 48,
                        "src_start_frame": 0,
                        "src_end_frame": 48,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 2,
                "track_name": "SilenceCut_SFX",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Whoosh_Quiet",
                        "file_path": str(sfx_quiet),
                        "tl_start": 0.0,
                        "tl_end": 1.0,
                        "tl_start_frame": 0,
                        "tl_end_frame": 24,
                        "src_start_frame": 0,
                        "src_end_frame": 24,
                        "clip_fps": 24.0,
                        "enabled": True,
                    },
                    {
                        "clip_index": 1,
                        "name": "Whoosh_Loud",
                        "file_path": str(sfx_loud),
                        "tl_start": 1.0,
                        "tl_end": 2.0,
                        "tl_start_frame": 24,
                        "tl_end_frame": 48,
                        "src_start_frame": 0,
                        "src_end_frame": 24,
                        "clip_fps": 24.0,
                        "enabled": True,
                    },
                ],
            },
        ],
    }

    settings = AudioMasterMixSettings(
        use_measured_vo_anchor=True,
        keep_vo_untouched=True,
        script_sfx_rel_db=-6.0,
    )
    tracks, total_dur, total_clips, measured_clips, vo_anchor = analyze_tracks_from_snapshot(
        snapshot, settings
    )
    assert total_clips == 3
    assert measured_clips == 3
    assert total_dur >= 2.0
    assert vo_anchor is not None and -16.0 <= vo_anchor <= -12.0

    # A1 MUST be locked as voiceover and untouched despite filename containing "bgm"
    assert tracks[0].role == "voiceover"
    assert tracks[0].clips[0].keep_untouched is True
    assert tracks[0].clips[0].final_gain_db == 0.0

    # A2 clips must be leveled individually relative to A1's real measured anchor
    assert tracks[1].role == "script_sfx"
    c_quiet, c_loud = tracks[1].clips
    assert c_quiet.final_gain_db > 4.0
    assert c_loud.final_gain_db < -6.0

    res = render_audio_master(
        tracks,
        settings,
        project_name="AnchorProj",
        timeline_name="MainTL",
        timeline_duration_sec=total_dur,
        vo_anchor_lufs=vo_anchor,
        media_root=tmp_path / "media",
    )
    # Only A2+ clips are exported for in-place replacement; A1 is never replaced
    assert len(res.rendered_clips) == 2
    assert all(rc.track_index == 2 for rc in res.rendered_clips)
    assert all(Path(rc.file_path).is_file() for rc in res.rendered_clips)
    assert [rc.tl_start_frame for rc in res.rendered_clips] == [0, 24]


def test_four_layer_classification_and_continuous_vo_following_ducking(tmp_path: Path) -> None:
    """Verify 4-layer auto-detection (Script SFX, B-Roll SFX, Icon SFX, BGM) & smooth VO-following ducking."""
    # VO is loud from 0.0-1.5s, quiet (-12 dB softer) from 1.5-3.0s, silent from 3.0-4.5s
    sr = MASTER_SAMPLE_RATE
    t_part = np.arange(int(1.5 * sr), dtype=np.float32) / float(sr)
    loud_amp = float((10.0 ** (-14.0 / 20.0)) * math.sqrt(2.0))
    quiet_amp = float((10.0 ** (-28.0 / 20.0)) * math.sqrt(2.0))
    vo_wave = np.concatenate(
        [
            loud_amp * np.sin(2.0 * math.pi * 320.0 * t_part),
            quiet_amp * np.sin(2.0 * math.pi * 320.0 * t_part),
            np.zeros_like(t_part),
        ]
    ).astype(np.float32)
    vo_wav = write_stereo_wav(tmp_path / "vo_dyn.wav", np.stack([vo_wave, vo_wave], axis=1), sr, 16)

    script_sfx = _make_sine_wav(tmp_path / "whoosh_transition.wav", 0.4, -10.0, freq_hz=850.0)
    broll_sfx = _make_sine_wav(tmp_path / "broll_city.wav", 4.5, -14.0, freq_hz=220.0)
    icon_sfx = _make_sine_wav(tmp_path / "pop_icon.wav", 0.25, -9.0, freq_hz=1100.0)
    bgm_wav = _make_sine_wav(tmp_path / "lofi_bgm.wav", 4.5, -10.0, freq_hz=180.0)

    snapshot = {
        "project_name": "FourLayerProj",
        "timeline_name": "MixTL",
        "timeline_fps": 24.0,
        "audio_track_count": 5,
        "tracks": [
            {
                "track_index": 1,
                "track_name": "Audio 1",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Voice_Main",
                        "file_path": str(vo_wav),
                        "tl_start": 0.0,
                        "tl_end": 4.5,
                        "tl_start_frame": 0,
                        "tl_end_frame": 108,
                        "src_start_frame": 0,
                        "src_end_frame": 108,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 2,
                "track_name": "SilenceCut_SFX",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Whoosh_Cut",
                        "file_path": str(script_sfx),
                        "tl_start": 3.2,
                        "tl_end": 3.6,
                        "tl_start_frame": 77,
                        "tl_end_frame": 86,
                        "src_start_frame": 0,
                        "src_end_frame": 10,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 3,
                "track_name": "B-Roll Audio",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Flow_BRoll_01",
                        "file_path": str(broll_sfx),
                        "tl_start": 0.0,
                        "tl_end": 4.5,
                        "tl_start_frame": 0,
                        "tl_end_frame": 108,
                        "src_start_frame": 0,
                        "src_end_frame": 108,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 4,
                "track_name": "SilenceCut_ImgAnim_SFX",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Pop_Icon_01",
                        "file_path": str(icon_sfx),
                        "tl_start": 2.0,
                        "tl_end": 2.25,
                        "tl_start_frame": 48,
                        "tl_end_frame": 54,
                        "src_start_frame": 0,
                        "src_end_frame": 6,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 5,
                "track_name": "SilenceCut_BGM",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Lofi_Beat",
                        "file_path": str(bgm_wav),
                        "tl_start": 0.0,
                        "tl_end": 4.5,
                        "tl_start_frame": 0,
                        "tl_end_frame": 108,
                        "src_start_frame": 0,
                        "src_end_frame": 108,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
        ],
    }

    settings = AudioMasterMixSettings(
        bgm_duck_under_vo_db=10.0,
        broll_sfx_duck_under_vo_db=6.0,
        ceiling_dbfs=-1.0,
    )

    tracks, total_dur, _, _, vo_anchor = analyze_tracks_from_snapshot(snapshot, settings)
    assert [t.role for t in tracks] == [
        "voiceover",
        "script_sfx",
        "broll_sfx",
        "icon_sfx",
        "bgm",
    ]

    res = render_audio_master(
        tracks,
        settings,
        project_name="FourLayerProj",
        timeline_name="MixTL",
        timeline_duration_sec=total_dur,
        vo_anchor_lufs=vo_anchor,
        media_root=tmp_path / "media",
    )

    assert len(res.rendered_clips) == 4
    assert len(res.stems) == 5
    assert Path(res.final_mix.file_path).is_file()
    assert res.final_mix.peak_dbfs <= -0.95

    # Inspect the individual rendered BGM clip WAV:
    # BGM during loud VO (0.4-1.2s) < BGM during quiet VO (1.9-2.7s) < BGM during silence (3.9-4.4s)
    bgm_clip_art = next(c for c in res.rendered_clips if c.role == "bgm")
    assert bgm_clip_art.ducking_applied is True
    bgm_stereo, _ = read_stereo_wav_float32(bgm_clip_art.file_path)
    bgm_loud_vo, _, _ = measure_stereo_loudness(bgm_stereo[int(0.4 * sr) : int(1.2 * sr)], sr)
    bgm_quiet_vo, _, _ = measure_stereo_loudness(bgm_stereo[int(1.9 * sr) : int(2.7 * sr)], sr)
    bgm_silent_vo, _, _ = measure_stereo_loudness(bgm_stereo[int(3.9 * sr) : int(4.4 * sr)], sr)
    assert bgm_silent_vo > bgm_quiet_vo + 1.0
    assert bgm_quiet_vo > bgm_loud_vo + 1.0

    # Inspect B-Roll SFX clip WAV: ducked under loud VO vs silence
    broll_clip_art = next(c for c in res.rendered_clips if c.role == "broll_sfx")
    broll_stereo, _ = read_stereo_wav_float32(broll_clip_art.file_path)
    broll_loud_vo, _, _ = measure_stereo_loudness(broll_stereo[int(0.4 * sr) : int(1.2 * sr)], sr)
    broll_silent_vo, _, _ = measure_stereo_loudness(broll_stereo[int(3.9 * sr) : int(4.4 * sr)], sr)
    assert broll_silent_vo - broll_loud_vo >= 4.0


def test_clip_override_skip_and_trim_on_a2(tmp_path: Path) -> None:
    """Per-clip skip and user_trim_db overrides apply strictly to the targeted A2+ clip."""
    vo_wav = _make_sine_wav(tmp_path / "vo.wav", 2.5, -15.0)
    wav_a = _make_sine_wav(tmp_path / "a.wav", 1.0, -20.0)
    wav_b = _make_sine_wav(tmp_path / "b.wav", 1.0, -20.0)

    snapshot = {
        "timeline_fps": 24.0,
        "tracks": [
            {
                "track_index": 1,
                "track_name": "Voice",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "VO",
                        "file_path": str(vo_wav),
                        "tl_start": 0.0,
                        "tl_end": 2.5,
                        "src_start_frame": 0,
                        "src_end_frame": 60,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 2,
                "track_name": "Script SFX",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "ClipA",
                        "file_path": str(wav_a),
                        "tl_start": 0.0,
                        "tl_end": 1.0,
                        "src_start_frame": 0,
                        "src_end_frame": 24,
                        "clip_fps": 24.0,
                        "enabled": True,
                    },
                    {
                        "clip_index": 1,
                        "name": "ClipB",
                        "file_path": str(wav_b),
                        "tl_start": 1.2,
                        "tl_end": 2.2,
                        "src_start_frame": 0,
                        "src_end_frame": 24,
                        "clip_fps": 24.0,
                        "enabled": True,
                    },
                ],
            },
        ],
    }
    settings = AudioMasterMixSettings()
    tracks, total_dur, _, _, vo_anchor = analyze_tracks_from_snapshot(snapshot, settings)
    res = render_audio_master(
        tracks,
        settings,
        timeline_duration_sec=total_dur,
        vo_anchor_lufs=vo_anchor,
        clip_overrides=[
            AudioMasterClipOverride(clip_id="A2_0", user_trim_db=-3.0, skip=False),
            AudioMasterClipOverride(clip_id="A2_1", user_trim_db=0.0, skip=True),
        ],
        media_root=tmp_path / "media",
    )
    assert len(res.rendered_clips) == 1
    assert res.rendered_clips[0].clip_id == "A2_0"
    assert res.tracks[1].clips[1].skip is True
    assert res.tracks[1].clips[0].user_trim_db == -3.0


def test_classify_video_backed_broll_and_short_icon_pops_and_legacy_normalization() -> None:
    # Video-backed clip on A3 -> broll_sfx (even if filename contains 'pop', 'icon', or 'popular')
    mp4_clips = [
        AudioMasterClipInfo(
            clip_id="A3_0",
            track_index=3,
            clip_index=0,
            name="popular_tech_icon_demo.mp4",
            file_path="/tmp/popular_tech_icon_demo.mp4",
            tl_start=0.0,
            tl_end=4.0,
            duration_sec=4.0,
        ),
        AudioMasterClipInfo(
            clip_id="A3_1",
            track_index=3,
            clip_index=1,
            name="white_sticker_scene.mp4",
            file_path="/tmp/white_sticker_scene.mp4",
            tl_start=5.0,
            tl_end=9.0,
            duration_sec=4.0,
        ),
    ]
    role_mp4, _ = classify_track_role(3, "Audio 3", mp4_clips, enabled=True)
    assert role_mp4 == "broll_sfx"

    # SilenceCut_Markings .mov should still classify as icon_sfx despite .mov extension
    marking_clip = AudioMasterClipInfo(
        clip_id="A4_0",
        track_index=4,
        clip_index=0,
        name="SilenceCut_Markings_Arrow.mov",
        file_path="/tmp/SilenceCut_Markings_Arrow.mov",
        tl_start=1.0,
        tl_end=3.0,
        duration_sec=2.0,
    )
    role_mark, _ = classify_track_role(4, "Audio 4", [marking_clip], enabled=True)
    assert role_mark == "icon_sfx"

    # Substring false-positives ('silicon', 'white', 'popular') on .wav must not match icon_sfx/script_sfx
    ambig_wav = AudioMasterClipInfo(
        clip_id="A5_0",
        track_index=5,
        clip_index=0,
        name="silicon_popular_white_track.wav",
        file_path="/tmp/silicon_popular_white_track.wav",
        tl_start=0.0,
        tl_end=30.0,
        duration_sec=30.0,
    )
    role_ambig, _ = classify_track_role(5, "Audio 5", [ambig_wav], enabled=True)
    assert role_ambig == "bgm"

    # Short <= 0.85s clips on A4 -> icon_sfx
    pop_clip = AudioMasterClipInfo(
        clip_id="A4_0",
        track_index=4,
        clip_index=0,
        name="Click_01.wav",
        file_path="/tmp/Click_01.wav",
        tl_start=1.0,
        tl_end=1.35,
        duration_sec=0.35,
    )
    role_icon, _ = classify_track_role(4, "Audio 4", [pop_clip], enabled=True)
    assert role_icon == "icon_sfx"

    # Previous master track -> ignore
    master_clip = AudioMasterClipInfo(
        clip_id="A6_0",
        track_index=6,
        clip_index=0,
        name="SilenceCut_Master_FinalMix.wav",
        file_path="/tmp/SilenceCut_Master_FinalMix.wav",
        tl_start=0.0,
        tl_end=10.0,
        duration_sec=10.0,
    )
    role_m, _ = classify_track_role(6, "Master Mix", [master_clip], enabled=True)
    assert role_m == "ignore"

    # Legacy settings & role normalization
    legacy_settings = AudioMasterMixSettings.model_validate(
        {"sfx_rel_db": -5.0, "broll_rel_db": -11.0, "broll_duck_under_vo_db": 7.0}
    )
    assert legacy_settings.script_sfx_rel_db == -5.0
    assert legacy_settings.broll_sfx_rel_db == -11.0
    assert legacy_settings.broll_sfx_duck_under_vo_db == 7.0

    legacy_clip = AudioMasterClipInfo.model_validate(
        {
            "clip_id": "A2_0",
            "track_index": 2,
            "clip_index": 0,
            "name": "x.wav",
            "file_path": "/tmp/x.wav",
            "tl_start": 0.0,
            "tl_end": 1.0,
            "duration_sec": 1.0,
            "role": "sfx",
        }
    )
    assert legacy_clip.role == "script_sfx"


def test_fastapi_audio_master_presets_render_and_duplicated_apply(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SILENCECUT_MEDIA_ROOT", str(tmp_path / "media"))
    client = TestClient(app)

    resp_p = client.get("/api/audio-master/presets")
    assert resp_p.status_code == 200
    presets = resp_p.json()
    assert len(presets) >= 4
    assert any(p["id"] == "youtube_punchy" for p in presets)

    vo_wav = _make_sine_wav(tmp_path / "vo_api.wav", 1.5, -16.0)
    bgm_wav = _make_sine_wav(tmp_path / "bgm_api.wav", 1.5, -10.0)
    render_payload = {
        "project_name": "ApiTest",
        "timeline_name": "TL1",
        "timeline_fps": 24.0,
        "timeline_duration_sec": 1.5,
        "settings": AudioMasterMixSettings().model_dump(),
        "tracks": [
            {
                "track_index": 1,
                "track_name": "Voice",
                "enabled": True,
                "role": "voiceover",
                "detected_role": "voiceover",
                "detection_reason": "Track A1 locked",
                "clip_count": 1,
                "clips": [
                    {
                        "clip_id": "A1_0",
                        "track_index": 1,
                        "clip_index": 0,
                        "name": "VO_1",
                        "file_path": str(vo_wav),
                        "tl_start": 0.0,
                        "tl_end": 1.5,
                        "tl_start_frame": 0,
                        "tl_end_frame": 36,
                        "duration_sec": 1.5,
                        "src_start_frame": 0,
                        "src_end_frame": 36,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 2,
                "track_name": "BGM",
                "enabled": True,
                "role": "bgm",
                "detected_role": "bgm",
                "detection_reason": "Track name matched BGM",
                "clip_count": 1,
                "clips": [
                    {
                        "clip_id": "A2_0",
                        "track_index": 2,
                        "clip_index": 0,
                        "name": "BGM_1",
                        "file_path": str(bgm_wav),
                        "tl_start": 0.0,
                        "tl_end": 1.5,
                        "tl_start_frame": 0,
                        "tl_end_frame": 36,
                        "duration_sec": 1.5,
                        "src_start_frame": 0,
                        "src_end_frame": 36,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
        ],
    }

    resp_r = client.post("/api/audio-master/render", json=render_payload)
    assert resp_r.status_code == 200
    data = resp_r.json()
    assert len(data["rendered_clips"]) == 1
    assert data["rendered_clips"][0]["track_index"] == 2
    assert data["final_mix"]["filename"] == "SilenceCut_Master_FinalMix.wav"

    # Audition audio streaming route must return the rendered WAV
    resp_a = client.get(data["final_mix"]["audio_url"])
    assert resp_a.status_code == 200
    assert resp_a.headers["content-type"] == "audio/wav"

    # Mock Resolve bridge and verify /apply sends duplicateTimeline=True & in_place_duplicated_timeline
    captured: dict = {}

    async def _fake_exec(action: str, payload: dict, timeout_sec: float = 60.0) -> dict:
        captured["action"] = action
        captured["payload"] = payload
        return {
            "source_timeline_name": "TL1",
            "timeline_name": "TL1_AudioMaster",
            "duplicated_timeline": True,
            "replaced_clips": len(payload.get("clips") or []),
            "failed_clips": 0,
            "untouched_tracks": [1],
            "placed_tracks": [{"role": "bgm", "label": "BGM", "track_index": 2, "replaced_clips": 1}],
            "muted_source_tracks": [],
            "removed_previous": 0,
        }

    monkeypatch.setattr(bridge_manager, "is_connected", lambda: True)
    monkeypatch.setattr(bridge_manager, "execute_command", _fake_exec)

    resp_apply = client.post(
        "/api/audio-master/apply",
        json={
            "job_id": data["job_id"],
            "output_mode": "in_place_duplicated_timeline",
            "duplicate_timeline": True,
            "rendered_clips": data["rendered_clips"],
            "stems": data["stems"],
            "final_mix": data["final_mix"],
            "timeline_fps": 24.0,
        },
    )
    assert resp_apply.status_code == 200
    apply_json = resp_apply.json()
    assert apply_json["duplicated_timeline"] is True
    assert apply_json["timeline_name"] == "TL1_AudioMaster"
    assert apply_json["replaced_clips"] == 1
    assert apply_json["untouched_tracks"] == [1]
    assert captured["action"] == "apply_audio_master"
    assert captured["payload"]["duplicateTimeline"] is True
    assert captured["payload"]["outputMode"] == "in_place_duplicated_timeline"
    assert len(captured["payload"]["clips"]) == 1
    assert captured["payload"]["clips"][0]["trackIndex"] == 2


def test_bgm_stays_audible_under_vo_and_vocal_pocket_carves_speech_band(tmp_path: Path) -> None:
    """Default preset keeps BGM clearly audible (~-18 dB) under VO and carves 1.8 kHz speech frequencies."""
    sr = MASTER_SAMPLE_RATE
    vo_wav = _make_sine_wav(tmp_path / "vo_steady.wav", 2.0, -14.0, freq_hz=320.0)
    bgm_bass = _make_sine_wav(tmp_path / "bgm_bass.wav", 2.0, -12.0, freq_hz=180.0)
    bgm_mid = _make_sine_wav(tmp_path / "bgm_mid.wav", 2.0, -12.0, freq_hz=1800.0)

    def _run_for_bgm(bgm_path: Path, pocket_db: float) -> float:
        snapshot = {
            "timeline_fps": 24.0,
            "tracks": [
                {
                    "track_index": 1,
                    "track_name": "Voice",
                    "enabled": True,
                    "items": [
                        {
                            "clip_index": 0,
                            "name": "VO",
                            "file_path": str(vo_wav),
                            "tl_start": 0.0,
                            "tl_end": 2.0,
                            "src_start_frame": 0,
                            "src_end_frame": 48,
                            "clip_fps": 24.0,
                            "enabled": True,
                        }
                    ],
                },
                {
                    "track_index": 2,
                    "track_name": "BGM",
                    "enabled": True,
                    "items": [
                        {
                            "clip_index": 0,
                            "name": "BGM_Track",
                            "file_path": str(bgm_path),
                            "tl_start": 0.0,
                            "tl_end": 2.0,
                            "src_start_frame": 0,
                            "src_end_frame": 48,
                            "clip_fps": 24.0,
                            "enabled": True,
                        }
                    ],
                },
            ],
        }
        settings = AudioMasterMixSettings(bgm_vocal_pocket_db=pocket_db)
        tracks, total_dur, _, _, vo_anchor = analyze_tracks_from_snapshot(snapshot, settings)
        res = render_audio_master(
            tracks,
            settings,
            timeline_duration_sec=total_dur,
            vo_anchor_lufs=vo_anchor,
            media_root=tmp_path / f"media_{bgm_path.stem}_{pocket_db}",
        )
        bgm_art = next(c for c in res.rendered_clips if c.role == "bgm")
        bgm_stereo, _ = read_stereo_wav_float32(bgm_art.file_path)
        mid_lufs, _, _ = measure_stereo_loudness(bgm_stereo[int(0.4 * sr) : int(1.6 * sr)], sr)
        return mid_lufs

    # Default YouTube Punchy keeps BGM clearly audible (~-11.5 dB under VO, ~-25.5 LUFS)
    # and carves the 1.8 kHz speech band so voice stays dominant without burying the music
    bass_with_pocket = _run_for_bgm(bgm_bass, pocket_db=2.5)
    mid_with_pocket = _run_for_bgm(bgm_mid, pocket_db=2.5)
    assert -27.5 <= bass_with_pocket <= -22.5
    # 1.8 kHz speech band in BGM is carved deeper than 180 Hz bass groove
    assert bass_with_pocket - mid_with_pocket >= 1.8


def test_bgm_under_continuous_vo_is_clearly_audible_and_never_flatlined(tmp_path: Path) -> None:
    """Reproduce SilenceCut continuous -14 LUFS VO + -12.1 LUFS musical BGM: BGM must stay clearly audible."""
    sr = MASTER_SAMPLE_RATE
    n = int(3.0 * sr)
    t = np.arange(n, dtype=np.float32) / float(sr)

    # Continuous speech-band VO at -14 LUFS (like SilenceCut after silences are removed)
    vo_wav = _make_sine_wav(tmp_path / "vo_continuous.wav", 3.0, -14.0, freq_hz=380.0)

    # Musical broadband BGM (bass 110 Hz + warm pad 330 Hz + mid 1600 Hz) at ~-12.1 LUFS
    raw_bgm = (
        0.55 * np.sin(2.0 * math.pi * 110.0 * t)
        + 0.35 * np.sin(2.0 * math.pi * 330.0 * t)
        + 0.20 * np.sin(2.0 * math.pi * 1600.0 * t)
    ).astype(np.float32)
    cur_rms = float(np.sqrt(np.mean(raw_bgm * raw_bgm)))
    target_rms = float(10.0 ** (-12.1 / 20.0))
    raw_bgm = np.clip(raw_bgm * (target_rms / max(cur_rms, 1e-6)), -0.95, 0.95)
    bgm_wav = write_stereo_wav(
        tmp_path / "Still_Horizon.wav", np.stack([raw_bgm, raw_bgm], axis=1), sr, 16
    )

    snapshot = {
        "timeline_fps": 24.0,
        "tracks": [
            {
                "track_index": 1,
                "track_name": "Audio 1",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "SilenceCut_Voice_Enhanced.wav",
                        "file_path": str(vo_wav),
                        "tl_start": 0.0,
                        "tl_end": 3.0,
                        "src_start_frame": 0,
                        "src_end_frame": 72,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 4,
                "track_name": "Audio 4",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "Still Horizon.wav",
                        "file_path": str(bgm_wav),
                        "tl_start": 0.0,
                        "tl_end": 3.0,
                        "src_start_frame": 0,
                        "src_end_frame": 72,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
        ],
    }

    settings = AudioMasterMixSettings()
    tracks, total_dur, _, _, vo_anchor = analyze_tracks_from_snapshot(snapshot, settings)
    res = render_audio_master(
        tracks,
        settings,
        timeline_duration_sec=total_dur,
        vo_anchor_lufs=vo_anchor,
        media_root=tmp_path / "media",
    )

    bgm_stem = next(s for s in res.stems if s.role == "bgm")
    bgm_clip = next(c for c in res.rendered_clips if c.role == "bgm")
    bgm_stereo, _ = read_stereo_wav_float32(bgm_clip.file_path)
    mid_slice = bgm_stereo[int(0.5 * sr) : int(2.5 * sr)]
    mid_lufs, mid_peak, _ = measure_stereo_loudness(mid_slice, sr)
    rms_amp = float(np.sqrt(np.mean(mid_slice * mid_slice)))

    # BGM must NEVER be crushed to -31.6 LUFS flatline; must stay clearly audible when soloed
    # while sitting comfortably ~10-13 dB below the -14 LUFS voiceover.
    assert -27.5 <= mid_lufs <= -22.5, f"BGM under VO was {mid_lufs} LUFS (expected -27.5..-22.5)"
    assert -27.5 <= bgm_stem.measured_lufs <= -22.5, f"BGM stem was {bgm_stem.measured_lufs} LUFS"
    assert rms_amp >= 0.035, f"BGM waveform too flat (RMS={rms_amp:.4f})"
    assert mid_peak <= -1.0


def test_heterogeneous_broll_clips_stay_audible_and_preserve_dynamics(tmp_path: Path) -> None:
    """Heterogeneous B-Roll clips (-27.5 LUFS SFX-only & -16.3 LUFS SFX+music) stay balanced & dynamic."""
    sr = MASTER_SAMPLE_RATE
    vo_wav = _make_sine_wav(tmp_path / "vo_broll.wav", 6.0, -14.0, freq_hz=360.0)

    # Clip 0: Quiet B-Roll with sparse SFX hits + subtle bed (~-27.5 LUFS, peak ~-7 dBFS)
    n_clip = int(2.5 * sr)
    t_c = np.arange(n_clip, dtype=np.float32) / float(sr)
    quiet_bed = 0.015 * np.sin(2.0 * math.pi * 240.0 * t_c)
    sfx_hit_env = np.exp(-0.5 * ((t_c - 1.0) / 0.08) ** 2).astype(np.float32)
    sfx_hit = 0.40 * sfx_hit_env * np.sin(2.0 * math.pi * 880.0 * t_c)
    broll_sparse = np.clip(quiet_bed + sfx_hit, -0.95, 0.95).astype(np.float32)
    broll_sparse_wav = write_stereo_wav(
        tmp_path / "01_sparse_sfx_broll.wav", np.stack([broll_sparse, broll_sparse], axis=1), sr, 16
    )

    # Clip 1: Dense B-Roll with SFX + background music (~-16.3 LUFS)
    dense_bed = 0.14 * np.sin(2.0 * math.pi * 220.0 * t_c) + 0.08 * np.sin(2.0 * math.pi * 660.0 * t_c)
    dense_hit = 0.25 * sfx_hit_env * np.sin(2.0 * math.pi * 920.0 * t_c)
    broll_dense = np.clip(dense_bed + dense_hit, -0.95, 0.95).astype(np.float32)
    broll_dense_wav = write_stereo_wav(
        tmp_path / "02_dense_music_broll.wav", np.stack([broll_dense, broll_dense], axis=1), sr, 16
    )

    snapshot = {
        "timeline_fps": 24.0,
        "tracks": [
            {
                "track_index": 1,
                "track_name": "Audio 1",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "VO",
                        "file_path": str(vo_wav),
                        "tl_start": 0.0,
                        "tl_end": 6.0,
                        "src_start_frame": 0,
                        "src_end_frame": 144,
                        "clip_fps": 24.0,
                        "enabled": True,
                    }
                ],
            },
            {
                "track_index": 2,
                "track_name": "B-Roll Linked SFX",
                "enabled": True,
                "items": [
                    {
                        "clip_index": 0,
                        "name": "01_sparse_sfx_broll.wav",
                        "file_path": str(broll_sparse_wav),
                        "tl_start": 0.2,
                        "tl_end": 2.7,
                        "src_start_frame": 0,
                        "src_end_frame": 60,
                        "clip_fps": 24.0,
                        "enabled": True,
                    },
                    {
                        "clip_index": 1,
                        "name": "02_dense_music_broll.wav",
                        "file_path": str(broll_dense_wav),
                        "tl_start": 3.0,
                        "tl_end": 5.5,
                        "src_start_frame": 0,
                        "src_end_frame": 60,
                        "clip_fps": 24.0,
                        "enabled": True,
                    },
                ],
            },
        ],
    }

    settings = AudioMasterMixSettings()
    tracks, total_dur, _, _, vo_anchor = analyze_tracks_from_snapshot(snapshot, settings)
    res = render_audio_master(
        tracks,
        settings,
        timeline_duration_sec=total_dur,
        vo_anchor_lufs=vo_anchor,
        media_root=tmp_path / "media",
    )

    broll_arts = [c for c in res.rendered_clips if c.role == "broll_sfx"]
    assert len(broll_arts) == 2

    lufs_list = []
    for art in broll_arts:
        st, _ = read_stereo_wav_float32(art.file_path)
        lufs, peak, _ = measure_stereo_loudness(st, sr)
        lufs_list.append(lufs)
        # Never crushed to -31.9 LUFS flatline
        assert -27.5 <= lufs <= -20.5, f"{art.name} rendered at {lufs} LUFS (expected -27.5..-20.5)"
        assert peak <= -0.95

    # Heterogeneous clips must converge to a consistent, organized level (within 3.5 dB)
    assert abs(lufs_list[0] - lufs_list[1]) <= 3.5, f"B-Roll spread too wide: {lufs_list}"

    # Sparse clip must keep its transient punch (crest factor >= 8 dB, not squashed flat)
    sparse_st, _ = read_stereo_wav_float32(broll_arts[0].file_path)
    sparse_rms = float(np.sqrt(np.mean(sparse_st * sparse_st)))
    sparse_peak = float(np.max(np.abs(sparse_st)))
    crest_db = 20.0 * math.log10(max(sparse_peak, 1e-6) / max(sparse_rms, 1e-6))
    assert crest_db >= 8.0, f"B-Roll transients over-compressed (crest={crest_db:.1f} dB)"


def test_k_weighting_prevents_sub_bass_rumble_from_over_attenuating_bgm() -> None:
    """ITU-R BS.1770 K-weighting must weight 50 Hz sub-bass lower than 1 kHz midrange."""
    sr = MASTER_SAMPLE_RATE
    n = int(2.0 * sr)
    t = np.arange(n, dtype=np.float32) / float(sr)
    amp = 0.25
    sub_bass = np.stack([amp * np.sin(2.0 * math.pi * 50.0 * t)] * 2, axis=1).astype(np.float32)
    mid_1k = np.stack([amp * np.sin(2.0 * math.pi * 1000.0 * t)] * 2, axis=1).astype(np.float32)
    high_3k = np.stack([amp * np.sin(2.0 * math.pi * 3000.0 * t)] * 2, axis=1).astype(np.float32)

    lufs_50, _, _ = measure_stereo_loudness(sub_bass, sr)
    lufs_1k, _, _ = measure_stereo_loudness(mid_1k, sr)
    lufs_3k, _, _ = measure_stereo_loudness(high_3k, sr)

    # Per ITU-R BS.1770-4: 50 Hz is attenuated by RLB high-pass, 3 kHz is boosted by +4 dB high-shelf
    assert lufs_1k - lufs_50 >= 1.5, f"Expected K-weighting to roll off 50 Hz: 50Hz={lufs_50}, 1kHz={lufs_1k}"
    assert lufs_3k - lufs_1k >= 2.0, f"Expected K-weighting shelf boost at 3 kHz: 1kHz={lufs_1k}, 3kHz={lufs_3k}"


def test_all_presets_keep_bgm_and_broll_audible_under_vo() -> None:
    """Every built-in preset must keep BGM and B-Roll clearly audible under VO (never -18 dB buried)."""
    from app.core.audio_master_engine import list_audio_master_presets

    for p in list_audio_master_presets():
        bgm_under_vo = p.bgm_rel_db - p.bgm_duck_under_vo_db
        broll_under_vo = p.broll_sfx_rel_db - p.broll_sfx_duck_under_vo_db
        assert -15.0 <= bgm_under_vo <= -8.0, f"{p.id}: BGM under VO={bgm_under_vo} dB"
        assert -14.5 <= broll_under_vo <= -7.0, f"{p.id}: B-Roll under VO={broll_under_vo} dB"
