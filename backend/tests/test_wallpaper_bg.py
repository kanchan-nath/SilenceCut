"""TDD tests for Background Wallpaper (V1 Auto-Loop + Smart Track Shift) feature."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.bridge.manager import bridge_manager
from app.core.wallpaper_engine import (
    compute_shift_plan,
    compute_wallpaper_tile_plan,
    filter_media_pool_clips,
    load_wallpaper_settings,
    match_wallpaper_clip,
    save_wallpaper_settings,
)
from app.core.wallpaper_schemas import (
    WallpaperClipInfo,
    WallpaperSettings,
    WallpaperTrackSummary,
)
from app.core.workflow_engine import WORKFLOW_FEATURE_REGISTRY
from app.main import app


# ---------------------------------------------------------------------------
# 1. Settings Persistence
# ---------------------------------------------------------------------------


def test_wallpaper_settings_default_and_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_file = tmp_path / "wallpaper_settings.json"
    monkeypatch.setenv("SILENCECUT_WALLPAPER_SETTINGS_PATH", str(settings_file))

    initial = load_wallpaper_settings()
    assert initial.default_clip_name == ""
    assert initial.lock_v1 is True
    assert initial.smart_shift is True
    assert initial.recent_clip_names == []

    updated = save_wallpaper_settings(
        WallpaperSettings(
            default_clip_name="macOS Wallpaper 20s Loop",
            lock_v1=True,
            smart_shift=True,
            recent_clip_names=["macOS Wallpaper 20s Loop", "Sonoma Loop"],
        )
    )
    assert settings_file.exists()
    assert updated.default_clip_name == "macOS Wallpaper 20s Loop"

    reloaded = load_wallpaper_settings()
    assert reloaded.default_clip_name == "macOS Wallpaper 20s Loop"
    assert reloaded.lock_v1 is True
    assert reloaded.smart_shift is True
    assert reloaded.recent_clip_names == ["macOS Wallpaper 20s Loop", "Sonoma Loop"]


# ---------------------------------------------------------------------------
# 2. Media Pool Clip Matching & Filtering
# ---------------------------------------------------------------------------


def _sample_clips() -> list[WallpaperClipInfo]:
    return [
        WallpaperClipInfo(
            media_id="m1",
            name="Screen Recording.mov",
            bin_path="Master",
            file_path="/Users/kanchannath/Movies/screen.mov",
            duration_sec=320.0,
            fps=30.0,
            width=1920,
            height=1080,
            is_compound=False,
        ),
        WallpaperClipInfo(
            media_id="m2",
            name="macOS Wallpaper 20s Loop",
            bin_path="Master/Assets",
            file_path="",
            duration_sec=20.0,
            fps=30.0,
            width=1920,
            height=1080,
            is_compound=True,
        ),
        WallpaperClipInfo(
            media_id="m3",
            name="macos wallpaper 20s loop",
            bin_path="Master/Old",
            file_path="",
            duration_sec=20.0,
            fps=30.0,
            width=1920,
            height=1080,
            is_compound=True,
        ),
    ]


def test_match_wallpaper_clip_precedence() -> None:
    clips = _sample_clips()

    # Exact case-sensitive match wins over case-insensitive match
    exact = match_wallpaper_clip(clips, "macOS Wallpaper 20s Loop")
    assert exact is not None
    assert exact.media_id == "m2"

    # Case-insensitive exact match
    ci = match_wallpaper_clip(clips, "SCREEN RECORDING.MOV")
    assert ci is not None
    assert ci.media_id == "m1"

    # Substring match
    sub = match_wallpaper_clip(clips, "Wallpaper 20s")
    assert sub is not None
    assert sub.media_id == "m2"

    # Missing match
    assert match_wallpaper_clip(clips, "NonExistentClip") is None
    assert match_wallpaper_clip(clips, "   ") is None


def test_filter_media_pool_clips() -> None:
    clips = _sample_clips()
    assert len(filter_media_pool_clips(clips, "")) == 3
    assert [c.media_id for c in filter_media_pool_clips(clips, "Assets")] == ["m2"]
    assert [c.media_id for c in filter_media_pool_clips(clips, "wallpaper")] == ["m2", "m3"]


# ---------------------------------------------------------------------------
# 3. Tiling Frame Math (Mixed FPS + Exact End Trim)
# ---------------------------------------------------------------------------


def test_compute_wallpaper_tile_plan_same_fps() -> None:
    tiles = compute_wallpaper_tile_plan(
        timeline_start_frame=108000,
        timeline_duration_sec=65.0,
        timeline_fps=30.0,
        clip_duration_sec=20.0,
        clip_fps=30.0,
    )
    assert len(tiles) == 4
    # First 3 tiles: full 20s = 600 frames each (inclusive endFrame = 599)
    assert tiles[0] == {"startFrame": 0, "endFrame": 599, "recordFrame": 108000}
    assert tiles[1] == {"startFrame": 0, "endFrame": 599, "recordFrame": 108600}
    assert tiles[2] == {"startFrame": 0, "endFrame": 599, "recordFrame": 109200}
    # Final tile: 5s = 150 frames (0..149)
    assert tiles[3] == {"startFrame": 0, "endFrame": 149, "recordFrame": 109800}


def test_compute_wallpaper_tile_plan_mixed_fps() -> None:
    # 60fps wallpaper clip placed on a 30fps timeline of 25s
    tiles = compute_wallpaper_tile_plan(
        timeline_start_frame=86400,
        timeline_duration_sec=25.0,
        timeline_fps=30.0,
        clip_duration_sec=10.0,
        clip_fps=60.0,
    )
    assert len(tiles) == 3
    # Full 10s tile: 600 native frames (0..599), 300 timeline frames
    assert tiles[0] == {"startFrame": 0, "endFrame": 599, "recordFrame": 86400}
    assert tiles[1] == {"startFrame": 0, "endFrame": 599, "recordFrame": 86700}
    # Tail 5s tile: 300 native frames (0..299), placed at 86400 + 600
    assert tiles[2] == {"startFrame": 0, "endFrame": 299, "recordFrame": 87000}


def test_compute_wallpaper_tile_plan_invalid_clip_duration() -> None:
    with pytest.raises(ValueError):
        compute_wallpaper_tile_plan(
            timeline_start_frame=0,
            timeline_duration_sec=30.0,
            timeline_fps=30.0,
            clip_duration_sec=0.0,
            clip_fps=30.0,
        )


# ---------------------------------------------------------------------------
# 4. Smart Track Shift & Re-Run Safety
# ---------------------------------------------------------------------------


def test_compute_shift_plan_shifts_highest_track_first() -> None:
    tracks = [
        WallpaperTrackSummary(track_index=1, clip_count=3, clip_names=["Screen.mov"], is_locked=False),
        WallpaperTrackSummary(track_index=2, clip_count=2, clip_names=["Facecam.mov"], is_locked=False),
    ]
    plan = compute_shift_plan(tracks, target_clip_name="macOS Wallpaper 20s Loop", smart_shift=True)
    assert plan.should_shift is True
    assert plan.replace_existing_v1 is False
    assert plan.v1_already_has_wallpaper is False
    assert [(m.from_track, m.to_track) for m in plan.moves] == [(2, 3), (1, 2)]


def test_compute_shift_plan_rerun_safety_avoids_double_shift() -> None:
    tracks = [
        WallpaperTrackSummary(
            track_index=1,
            clip_count=5,
            clip_names=["macOS Wallpaper 20s Loop"],
            is_locked=True,
        ),
        WallpaperTrackSummary(track_index=2, clip_count=3, clip_names=["Screen.mov"], is_locked=False),
        WallpaperTrackSummary(track_index=3, clip_count=2, clip_names=["Facecam.mov"], is_locked=False),
    ]
    plan = compute_shift_plan(tracks, target_clip_name="macOS Wallpaper 20s Loop", smart_shift=True)
    assert plan.v1_already_has_wallpaper is True
    assert plan.should_shift is False
    assert plan.replace_existing_v1 is True
    assert plan.moves == []


def test_compute_shift_plan_empty_v1_no_shift() -> None:
    tracks = [
        WallpaperTrackSummary(track_index=1, clip_count=0, clip_names=[], is_locked=False),
        WallpaperTrackSummary(track_index=2, clip_count=2, clip_names=["Screen.mov"], is_locked=False),
    ]
    plan = compute_shift_plan(tracks, target_clip_name="macOS Wallpaper 20s Loop", smart_shift=True)
    assert plan.should_shift is False
    assert plan.replace_existing_v1 is False


# ---------------------------------------------------------------------------
# 5. FastAPI Routes & Workflow Studio Integration
# ---------------------------------------------------------------------------


def test_wallpaper_routes_settings_context_apply_remove(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_file = tmp_path / "wallpaper_settings.json"
    monkeypatch.setenv("SILENCECUT_WALLPAPER_SETTINGS_PATH", str(settings_file))
    client = TestClient(app)

    # Save settings via PUT
    put_res = client.put(
        "/api/wallpaper-bg/settings",
        json={
            "default_clip_name": "macOS Wallpaper 20s Loop",
            "lock_v1": True,
            "smart_shift": True,
        },
    )
    assert put_res.status_code == 200
    assert put_res.json()["default_clip_name"] == "macOS Wallpaper 20s Loop"

    # Disconnected context returns connected=False with saved default
    monkeypatch.setattr(bridge_manager, "is_connected", lambda: False)
    ctx_off = client.get("/api/wallpaper-bg/context")
    assert ctx_off.status_code == 200
    assert ctx_off.json()["connected"] is False
    assert ctx_off.json()["settings"]["default_clip_name"] == "macOS Wallpaper 20s Loop"

    # Connected context auto-matches saved clip and computes smart shift preview
    monkeypatch.setattr(bridge_manager, "is_connected", lambda: True)
    mock_exec = AsyncMock(
        return_value={
            "project_name": "DemoProj",
            "timeline_name": "Main Timeline",
            "timeline_fps": 30.0,
            "timeline_start_frame": 108000,
            "timeline_end_frame": 109950,
            "timeline_duration_sec": 65.0,
            "video_track_count": 2,
            "tracks": [
                {"track_index": 1, "clip_count": 2, "clip_names": ["Screen.mov"], "is_locked": False},
                {"track_index": 2, "clip_count": 1, "clip_names": ["Facecam.mov"], "is_locked": False},
            ],
            "clips": [
                {
                    "media_id": "m2",
                    "name": "macOS Wallpaper 20s Loop",
                    "bin_path": "Master/Assets",
                    "file_path": "",
                    "duration_sec": 20.0,
                    "fps": 30.0,
                    "width": 1920,
                    "height": 1080,
                    "is_compound": True,
                }
            ],
        }
    )
    monkeypatch.setattr(bridge_manager, "execute_command", mock_exec)

    ctx_on = client.get("/api/wallpaper-bg/context")
    assert ctx_on.status_code == 200
    body = ctx_on.json()
    assert body["connected"] is True
    assert body["matched_clip"]["name"] == "macOS Wallpaper 20s Loop"
    assert body["shift_plan"]["should_shift"] is True
    assert body["shift_plan"]["moves"] == [
        {"from_track": 2, "to_track": 3, "clip_count": 1},
        {"from_track": 1, "to_track": 2, "clip_count": 2},
    ]

    # Apply wallpaper
    apply_mock = AsyncMock(
        return_value={
            "clip_name": "macOS Wallpaper 20s Loop",
            "tiles_placed": 4,
            "shifted_tracks": True,
            "shifted_clips": 3,
            "replaced_existing_v1": False,
            "v1_locked": True,
            "timeline_duration_sec": 65.0,
            "project_saved": True,
        }
    )
    monkeypatch.setattr(bridge_manager, "execute_command", apply_mock)
    apply_res = client.post(
        "/api/wallpaper-bg/apply",
        json={
            "clip_name": "macOS Wallpaper 20s Loop",
            "smart_shift": True,
            "lock_v1": True,
        },
    )
    assert apply_res.status_code == 200
    assert apply_res.json()["tiles_placed"] == 4
    assert apply_res.json()["v1_locked"] is True
    call_action, call_payload = apply_mock.call_args.args
    assert call_action == "apply_wallpaper_bg"
    assert call_payload["videoOnly"] is True
    assert call_payload["smartShift"] is True
    assert call_payload["lockV1"] is True

    # Remove wallpaper
    remove_mock = AsyncMock(
        return_value={
            "removed_clips": 4,
            "unshifted_tracks": True,
            "v1_unlocked": True,
            "project_saved": True,
        }
    )
    monkeypatch.setattr(bridge_manager, "execute_command", remove_mock)
    rem_res = client.post(
        "/api/wallpaper-bg/remove",
        json={"unshift_tracks": True, "unlock_v1": True},
    )
    assert rem_res.status_code == 200
    assert rem_res.json()["removed_clips"] == 4


def test_wallpaper_bg_registered_in_workflow_studio() -> None:
    ids = {f.feature_id: f for f in WORKFLOW_FEATURE_REGISTRY}
    assert "wallpaper_bg" in ids
    meta = ids["wallpaper_bg"]
    assert meta.execution_mode == "auto"
    assert meta.supports_remove is True
    assert meta.default_track_index == 1


def test_wallpaper_workflow_autorun_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SILENCECUT_WORKFLOWS_PATH", str(tmp_path / "workflows.json"))
    monkeypatch.setenv("SILENCECUT_WORKFLOW_HISTORY_PATH", str(tmp_path / "workflow_history.json"))
    monkeypatch.setenv("SILENCECUT_WALLPAPER_SETTINGS_PATH", str(tmp_path / "wallpaper_settings.json"))
    monkeypatch.setattr(bridge_manager, "is_connected", lambda: True)

    calls: list[tuple[str, dict]] = []

    async def fake_exec(action: str, payload: dict):
        calls.append((action, payload))
        if action == "apply_wallpaper_bg":
            return {
                "clip_name": payload.get("clipName") or "macOS Wallpaper 20s Loop",
                "tiles_placed": 5,
                "shifted_tracks": True,
                "shifted_clips": 2,
                "replaced_existing_v1": False,
                "v1_locked": True,
                "timeline_duration_sec": 95.0,
                "project_saved": True,
            }
        if action == "remove_wallpaper_bg":
            return {
                "removed_clips": 5,
                "unshifted_tracks": True,
                "v1_unlocked": True,
                "project_saved": True,
            }
        raise AssertionError(f"Unexpected action: {action}")

    monkeypatch.setattr(bridge_manager, "execute_command", fake_exec)

    client = TestClient(app)
    wf = client.post("/api/workflows", json={"name": "Mac Wallpaper Flow"}).json()
    wf_id = wf["id"]
    client.post(
        f"/api/workflows/{wf_id}/steps",
        json={
            "feature_id": "wallpaper_bg",
            "label": "Background Wallpaper (V1)",
            "params": {
                "clip_name": "macOS Wallpaper 20s Loop",
                "smart_shift": True,
                "lock_v1": True,
            },
        },
    )

    run_res = client.post(f"/api/workflows/{wf_id}/run", json={"workflow_id": wf_id})
    assert run_res.status_code == 200
    assert run_res.json()["status"] == "completed"
    assert calls[0][0] == "apply_wallpaper_bg"
    assert calls[0][1]["clipName"] == "macOS Wallpaper 20s Loop"

    undo_res = client.post(f"/api/workflows/{wf_id}/undo")
    assert undo_res.status_code == 200
    assert undo_res.json()["steps_processed"] == 1
    assert calls[1][0] == "remove_wallpaper_bg"
    assert calls[1][1]["unshiftTracks"] is True


def test_wallpaper_import_local_and_render_preview_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SILENCECUT_MEDIA_ROOT", str(tmp_path / "media"))
    monkeypatch.setenv("SILENCECUT_WALLPAPER_SETTINGS_PATH", str(tmp_path / "wallpaper_settings.json"))
    monkeypatch.setattr(bridge_manager, "is_connected", lambda: True)
    client = TestClient(app)

    # Missing file returns 404
    missing_res = client.post(
        "/api/wallpaper-bg/import-local",
        json={"file_path": str(tmp_path / "does_not_exist.mp4")},
    )
    assert missing_res.status_code == 404

    # Valid local file imports cleanly
    sample_mp4 = tmp_path / "wallpaper.mp4"
    sample_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2048)

    async def fake_import(action: str, payload: dict):
        if action == "import_wallpaper_local":
            return {
                "clip": {
                    "media_id": "m_local",
                    "name": "wallpaper.mp4",
                    "bin_path": "Master/SilenceCut Wallpaper",
                    "file_path": str(sample_mp4),
                    "duration_sec": 20.0,
                    "fps": 30.0,
                    "width": 1920,
                    "height": 1080,
                    "is_compound": False,
                }
            }
        if action == "render_wallpaper_preview":
            out_file = Path(payload["outputDir"]) / f"{payload['customName']}.mp4"
            out_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2048)
            return {
                "clip_name": payload["clipName"],
                "rendered_path": str(out_file),
                "duration_sec": 20.0,
            }
        raise AssertionError(f"Unexpected action: {action}")

    monkeypatch.setattr(bridge_manager, "execute_command", fake_import)

    imp_res = client.post(
        "/api/wallpaper-bg/import-local",
        json={"file_path": str(sample_mp4), "set_as_default": True},
    )
    assert imp_res.status_code == 200
    assert imp_res.json()["clip"]["name"] == "wallpaper.mp4"
    assert imp_res.json()["clip"]["preview_url"] is not None

    # Render preview for Compound Clip
    prev_res = client.post(
        "/api/wallpaper-bg/render-preview",
        json={"clip_name": "macOS Wallpaper 20s Loop", "clip_media_id": "m2"},
    )
    assert prev_res.status_code == 200
    assert prev_res.json()["cached"] is False
    assert prev_res.json()["preview_url"].startswith("/api/wallpaper-bg/preview-media?path=")

    # Second call reuses cached preview without calling Resolve again
    cached_res = client.post(
        "/api/wallpaper-bg/render-preview",
        json={"clip_name": "macOS Wallpaper 20s Loop", "clip_media_id": "m2"},
    )
    assert cached_res.status_code == 200
    assert cached_res.json()["cached"] is True
