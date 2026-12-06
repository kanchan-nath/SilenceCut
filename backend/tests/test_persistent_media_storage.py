"""Regression & integration tests for persistent Resolve media storage across all 10 SilenceCut features.

Ensures that:
1. No Resolve-imported asset (SFX, BGM, Voice, Markings, B-Roll uploads, Audio FX,
   Transitions overlays, Facecam Mode B) is written under TEMP_ROOT or /tmp.
2. Simulating a 5-hour Resolve quit + SilenceCut restart (`cleanup_stale_temp_dirs(max_age_sec=0)`)
   deletes scratch temp dirs while keeping 100% of persistent Resolve assets intact.
3. Project-scoped folders follow active Resolve project switches via BridgeManager.
4. All browser audio/preview/download streaming routes still serve files after temp cleanup.
5. SilenceCut.lua auto-saves the Resolve project (`SaveProject`) after every mutating action.
"""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.bridge.manager import bridge_manager
from app.config import PERSISTENT_MEDIA_ROOT, REPO_ROOT, TEMP_ROOT
from app.core.broll_engine import BROLL_UPLOAD_ROOT
from app.core.ffmpeg_io import cleanup_job_dir, cleanup_stale_temp_dirs
from app.core.markings_engine import MARKINGS_CACHE_DIR
from app.core.media_storage import (
    DEFAULT_PROJECT_FOLDER,
    SHARED_FOLDER_NAME,
    find_job_media_file,
    get_project_media_dir,
    get_shared_media_dir,
    is_under_temp_dir,
    sanitize_path_segment,
)
from app.core.transitions_engine import TRANSITIONS_CACHE_DIR
from app.main import app
from app.models.schemas import BridgeRegisterRequest, BridgeResultRequest


def _write_test_wav(path: Path, duration_sec: float = 0.6, sr: int = 48000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(round(duration_sec * sr))
    t = np.linspace(0.0, duration_sec, n, endpoint=False)
    tone = (0.3 * np.sin(2.0 * math.pi * 440.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(tone.tobytes())
    return path


@pytest.fixture(autouse=True)
def _isolated_media_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Redirect SILENCECUT_MEDIA_ROOT to a clean per-test directory outside TEMP_ROOT."""
    persistent_root = tmp_path / "persistent_media"
    persistent_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SILENCECUT_MEDIA_ROOT", str(persistent_root))
    bridge_manager.reset_for_tests()
    yield persistent_root
    bridge_manager.reset_for_tests()


def test_default_constants_are_never_under_temp_dir() -> None:
    """Module-level persistent roots for Markings, Transitions, and B-Roll must never live in /tmp."""
    assert not is_under_temp_dir(PERSISTENT_MEDIA_ROOT)
    assert not is_under_temp_dir(MARKINGS_CACHE_DIR)
    assert not is_under_temp_dir(TRANSITIONS_CACHE_DIR)
    assert not is_under_temp_dir(BROLL_UPLOAD_ROOT)


def test_sanitize_path_segment_prevents_traversal() -> None:
    assert sanitize_path_segment("My Video #1 / Final") == "My_Video_1_Final"
    assert sanitize_path_segment("../../etc/passwd") == "etc_passwd"
    assert sanitize_path_segment("   ") == DEFAULT_PROJECT_FOLDER
    assert sanitize_path_segment(None) == DEFAULT_PROJECT_FOLDER


def test_project_scoped_dir_tracks_active_resolve_project(_isolated_media_root: Path) -> None:
    bridge_manager.register(
        BridgeRegisterRequest(
            product="DaVinci Resolve",
            version="21.2.0",
            project_name="YouTube Ep 42",
            timeline_name="Main Cut",
            timeline_fps=24.0,
        )
    )
    sfx_dir = get_project_media_dir("sfx", "job123")
    assert sfx_dir == _isolated_media_root / "YouTube_Ep_42" / "sfx" / "job123"
    assert sfx_dir.is_dir()

    # Switching project via BridgeManager.submit_result updates target folder automatically
    bridge_manager.submit_result(
        BridgeResultRequest(
            command_id="nonexistent_ok",
            ok=True,
            data={"project_name": "Client Reel 2026", "timeline_name": "Reel v2"},
        )
    )
    bgm_dir = get_project_media_dir("bgm", "job456")
    assert bgm_dir == _isolated_media_root / "Client_Reel_2026" / "bgm" / "job456"
    assert bgm_dir.is_dir()


def test_find_job_media_file_survives_project_switch(_isolated_media_root: Path) -> None:
    voice_dir = get_project_media_dir("voice", "job_abc", project_name="Project_Alpha")
    target = voice_dir / "SilenceCut_Voice_Enhanced.wav"
    target.write_bytes(b"RIFFtest")

    # Switch active project to a different project — streaming endpoint must still find job_abc!
    bridge_manager.register(
        BridgeRegisterRequest(
            product="DaVinci Resolve",
            version="21.2.0",
            project_name="Project_Beta",
            timeline_name="Timeline 1",
            timeline_fps=24.0,
        )
    )
    found = find_job_media_file("voice", "job_abc", "SilenceCut_Voice_Enhanced.wav")
    assert found == target
    # Traversal attempt must be rejected
    assert find_job_media_file("voice", "job_abc", "../secret.wav") is None


def test_five_hour_restart_temp_cleanup_preserves_all_feature_media(
    _isolated_media_root: Path,
    tmp_path: Path,
) -> None:
    """Simulates quitting Resolve, waiting 5+ hours, and restarting SilenceCut server."""
    fake_temp_root = tmp_path / "fake_temp_silencecut"
    scratch_job = fake_temp_root / "scratch_silence_job"
    scratch_job.mkdir(parents=True, exist_ok=True)
    (scratch_job / "audio.wav").write_bytes(b"scratch")

    # Create persistent assets for every media-producing feature
    persisted_files: list[Path] = []
    for feature in ("sfx", "bgm", "voice", "broll_uploads", "audio_fx", "facecam"):
        fdir = get_project_media_dir(feature, "job_persist", project_name="Demo_Project")
        fpath = fdir / f"{feature}_asset.bin"
        fpath.write_bytes(b"persistent_payload")
        persisted_files.append(fpath)

    for shared_feat in ("markings", "transitions"):
        sdir = get_shared_media_dir(shared_feat)
        spath = sdir / f"{shared_feat}_overlay.mov"
        spath.write_bytes(b"persistent_mov")
        persisted_files.append(spath)

    # Simulate 5-hour age purge on TEMP_ROOT (max_age_sec=0 removes every temp subdir)
    removed = cleanup_stale_temp_dirs(temp_root=fake_temp_root, max_age_sec=0)
    assert removed == 1
    assert not scratch_job.exists()

    # Also simulate Silence Removal cleaning its own TEMP_ROOT / job_persist dir
    same_id_temp = fake_temp_root / "job_persist"
    same_id_temp.mkdir(parents=True, exist_ok=True)
    cleanup_job_dir(same_id_temp)
    assert not same_id_temp.exists()

    # Every single Resolve-imported persistent asset MUST still exist outside TEMP_ROOT!
    for fpath in persisted_files:
        assert fpath.is_file(), f"Persistent media was unexpectedly deleted: {fpath}"
        assert fake_temp_root.resolve() not in fpath.resolve().parents
        assert TEMP_ROOT.resolve() not in fpath.resolve().parents


def test_api_routes_persist_media_and_survive_temp_purge(
    _isolated_media_root: Path,
    tmp_path: Path,
) -> None:
    """End-to-end HTTP verification for SFX, BGM, Voice, Markings, B-Roll, Audio FX, Transitions, Health."""
    bridge_manager.register(
        BridgeRegisterRequest(
            product="DaVinci Resolve",
            version="21.2.0",
            project_name="My_YT_Video",
            timeline_name="Main",
            timeline_fps=24.0,
        )
    )
    client = TestClient(app)

    # 1. /api/health reports persistent media_root
    health = client.get("/api/health")
    assert health.status_code == 200
    assert Path(health.json()["system"]["media_root"]) == _isolated_media_root

    # 2. Voice upload -> saved under persistent root & streamable
    wav_in = _write_test_wav(tmp_path / "sample_voice.wav", duration_sec=0.5)
    with wav_in.open("rb") as fh:
        up_res = client.post(
            "/api/voice/upload",
            files={"file": ("sample_voice.wav", fh, "audio/wav")},
            data={"job_id": "voice_job_1"},
        )
    assert up_res.status_code == 200, up_res.text
    raw_voice_path = Path(up_res.json()["raw_wav_path"])
    assert _isolated_media_root in raw_voice_path.parents
    assert raw_voice_path.is_file()
    assert client.get("/api/voice/audio/voice_job_1/raw").status_code == 200

    # 3. Audio FX process -> saved under persistent root & streamable
    fx_res = client.post(
        "/api/audio-fx/process",
        json={
            "job_id": "fx_job_1",
            "source_mode": "file",
            "file_path": str(wav_in),
            "dispatch_to_resolve": False,
            "settings": {
                "preset_id": "telephone",
                "steps": [{"effect_id": "telephone", "enabled": True, "mix": 1.0}],
            },
        },
    )
    assert fx_res.status_code == 200, fx_res.text
    fx_clip = fx_res.json()["clips"][0]
    fx_path = Path(fx_clip["output_wav_path"])
    assert _isolated_media_root in fx_path.parents
    assert fx_path.is_file()
    assert client.get(fx_clip["preview_url"]).status_code == 200

    # 4. BGM upload -> saved under persistent root & streamable
    with wav_in.open("rb") as fh:
        bgm_res = client.post(
            "/api/bgm/upload",
            files={"file": ("sample_bgm.wav", fh, "audio/wav")},
            data={"job_id": "bgm_job_1"},
        )
    assert bgm_res.status_code == 200, bgm_res.text
    bgm_raw_path = Path(bgm_res.json()["raw_wav_path"])
    assert _isolated_media_root in bgm_raw_path.parents
    assert bgm_raw_path.is_file()
    assert client.get("/api/bgm/audio/bgm_job_1/raw").status_code == 200

    # 5. SFX render -> saved under persistent root
    sfx_res = client.post(
        "/api/sfx/render",
        json={
            "job_id": "sfx_job_1",
            "dispatch_to_resolve": False,
            "cues": [
                {
                    "id": "cue_1",
                    "asset_id": "test_whoosh",
                    "asset_name": "Test Whoosh",
                    "category": "whoosh",
                    "sync_mode": "peak",
                    "cached_wav_path": str(wav_in),
                    "timestamp_sec": 1.0,
                    "peak_offset_ms": 50,
                    "duration_ms": 400,
                    "track_index": 2,
                    "record_frame": 24,
                    "target_gain_db": -12.0,
                    "reason": "test",
                }
            ],
        },
    )
    assert sfx_res.status_code == 200, sfx_res.text
    sfx_out_dir = Path(sfx_res.json()["output_dir"])
    sfx_wav = Path(sfx_res.json()["cues"][0]["rendered_wav_path"])
    assert _isolated_media_root in sfx_out_dir.parents
    assert sfx_wav.is_file()

    # 6. B-Roll upload -> saved under persistent per-project root (NOT /tmp/silencecut/broll_uploads)
    broll_res = client.post(
        "/api/broll/upload-videos",
        files=[("files", ("01_intro.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4"))],
    )
    assert broll_res.status_code == 200, broll_res.text
    broll_folder = Path(broll_res.json()["folder_path"])
    assert _isolated_media_root in broll_folder.parents
    assert (broll_folder / "01_intro.mp4").is_file()

    # 7. Markings preview audio -> saved under persistent _Shared/markings & streamable
    mark_res = client.post(
        "/api/markings/preview-audio",
        json={"scratch_sound": "felt_marker", "draw_duration_sec": 0.4, "total_duration_sec": 1.0},
    )
    assert mark_res.status_code == 200, mark_res.text
    mark_url = mark_res.json()["audio_url"]
    assert client.get(mark_url).status_code == 200
    assert any((_isolated_media_root / SHARED_FOLDER_NAME / "markings").glob("*.wav"))

    # 8. Transitions preview SFX -> saved under persistent _Shared/transitions & streamable
    trans_res = client.post(
        "/api/transitions/preview-sfx",
        json={"preset_id": "whip_pan_left", "sfx_style": "auto", "duration_sec": 0.42},
    )
    assert trans_res.status_code == 200, trans_res.text
    trans_url = trans_res.json()["audio_url"]
    assert client.get(trans_url).status_code == 200
    assert any((_isolated_media_root / SHARED_FOLDER_NAME / "transitions").glob("*.wav"))

    # Simulate startup temp purge of TEMP_ROOT (max_age_sec=0)
    cleanup_stale_temp_dirs(temp_root=TEMP_ROOT, max_age_sec=0)

    # Every single file and streaming endpoint must STILL work after purge!
    assert raw_voice_path.is_file()
    assert fx_path.is_file()
    assert bgm_raw_path.is_file()
    assert sfx_wav.is_file()
    assert (broll_folder / "01_intro.mp4").is_file()
    assert client.get("/api/voice/audio/voice_job_1/raw").status_code == 200
    assert client.get("/api/bgm/audio/bgm_job_1/raw").status_code == 200
    assert client.get(fx_clip["preview_url"]).status_code == 200
    assert client.get(mark_url).status_code == 200
    assert client.get(trans_url).status_code == 200


def test_silencecut_lua_autosaves_project_on_all_mutating_actions() -> None:
    """Verify SilenceCut.lua calls SaveProject() on every mutating Resolve bridge command."""
    lua_path = REPO_ROOT / "resolve" / "scripts" / "SilenceCut.lua"
    lua_src = lua_path.read_text(encoding="utf-8")

    assert "pm:SaveProject()" in lua_src
    assert "_save_current_project()" in lua_src
    expected_mutating = [
        "create_cut_timeline",
        "insert_captions",
        "apply_sfx",
        "apply_bgm",
        "apply_voice",
        "apply_markings",
        "apply_broll",
        "apply_audio_fx",
        "apply_native_transitions",
        "apply_overlay_transitions",
        "apply_facecam_color_grade",
        "apply_facecam_video_overlay",
    ]
    for action in expected_mutating:
        assert f"{action} = true" in lua_src, f"Missing auto-save registration for {action}"
