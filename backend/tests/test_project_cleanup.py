"""Unit & API tests for the Clean Everything (project & cache cleanup) feature."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.bridge.manager import bridge_manager
from app.core.project_cleanup import (
    build_disk_cleanup_preview,
    execute_disk_cleanup,
    find_project_cache_dirs,
    safe_delete_target,
)
from app.main import app
from app.models.schemas import BridgeRegisterRequest


def _make_file(path: Path, size: int = 1024) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_disk_preview_and_scoped_cleanup_preserves_other_projects_and_shared(tmp_path: Path):
    media_root = tmp_path / "SilenceCut Media"
    temp_root = tmp_path / "tmp_silencecut"
    cache_root = tmp_path / "CacheClip"

    # Active project files
    _make_file(media_root / "My_Video_Project" / "bgm" / "job1" / "mix.wav", 4096)
    _make_file(media_root / "My_Video_Project" / "voice" / "job2" / "clean.wav", 2048)
    # Other project + _Shared (must NOT be touched by default)
    _make_file(media_root / "Other_Project" / "bgm" / "keep.wav", 8192)
    _make_file(media_root / "_Shared" / "markings" / "circle.mov", 16384)
    # Temp scratch
    _make_file(temp_root / "job_abc" / "audio.wav", 1024)
    # Resolve CacheClip: active project UUID + another project UUID
    active_uid = "A1B2C3D4-1111-2222-3333-444455556666"
    other_uid = "FFFFFFFF-9999-8888-7777-666655554444"
    _make_file(cache_root / active_uid / "audio" / "c1.dvcc", 5000)
    _make_file(cache_root / other_uid / "audio" / "c2.dvcc", 9000)

    preview = build_disk_cleanup_preview(
        project_name="My Video Project",
        project_unique_id=active_uid.lower(),
        media_root=media_root,
        temp_root=temp_root,
        cache_root_override=cache_root,
    )

    assert preview["project_slug"] == "My_Video_Project"
    assert preview["project_cache"]["found"] is True
    assert preview["project_cache"]["size_bytes"] == 5000
    assert preview["all_resolve_cache"]["size_bytes"] == 14000
    assert preview["project_media"]["size_bytes"] == 6144
    assert preview["shared_media"]["size_bytes"] == 16384
    assert preview["temp_files"]["size_bytes"] == 1024
    assert preview["default_freed_bytes"] == 5000 + 6144 + 1024

    result = execute_disk_cleanup(
        project_name="My Video Project",
        project_unique_id=active_uid,
        clean_project_cache=True,
        clean_all_resolve_cache=False,
        clean_project_media=True,
        clean_shared_media=False,
        clean_temp_files=True,
        media_root=media_root,
        temp_root=temp_root,
        cache_root_override=cache_root,
    )

    assert result["cache_bytes_freed"] == 5000
    assert result["project_media_bytes_freed"] == 6144
    assert result["shared_media_bytes_freed"] == 0
    assert result["temp_bytes_freed"] == 1024
    assert result["total_bytes_freed"] == 5000 + 6144 + 1024

    # Active project artifacts are gone
    assert not (media_root / "My_Video_Project").exists()
    assert not (cache_root / active_uid).exists()
    assert temp_root.is_dir() and list(temp_root.iterdir()) == []

    # Other project, _Shared, and other project's CacheClip remain intact
    assert (media_root / "Other_Project" / "bgm" / "keep.wav").is_file()
    assert (media_root / "_Shared" / "markings" / "circle.mov").is_file()
    assert (cache_root / other_uid / "audio" / "c2.dvcc").is_file()


def test_safe_delete_refuses_outside_allowed_root(tmp_path: Path):
    allowed = tmp_path / "allowed"
    outside = tmp_path / "raw_footage"
    allowed.mkdir()
    _make_file(outside / "camera_clip.mp4", 2048)

    deleted_files, freed_bytes, warnings = safe_delete_target(
        outside,
        allowed,
        remove_self=True,
    )

    assert deleted_files == 0
    assert freed_bytes == 0
    assert warnings
    assert (outside / "camera_clip.mp4").is_file()


def test_find_project_cache_dirs_matches_uuid_without_dashes(tmp_path: Path):
    cache_root = tmp_path / "CacheClip"
    target = cache_root / "12345678-abcd-ef00-1111-222233334444"
    target.mkdir(parents=True)

    matches = find_project_cache_dirs(cache_root, "12345678abcdef001111222233334444")
    assert matches == [target]


def test_cleanup_execute_requires_explicit_confirm():
    bridge_manager.reset_for_tests()
    client = TestClient(app)

    resp = client.post(
        "/api/cleanup/execute",
        json={"confirm": False, "clean_resolve_project": True},
    )
    assert resp.status_code == 400
    assert "confirm=true" in resp.json()["detail"]


def test_cleanup_api_preview_and_execute_with_mocked_bridge(tmp_path: Path):
    bridge_manager.reset_for_tests()
    bridge_manager.register(
        BridgeRegisterRequest(
            product="DaVinci Resolve",
            version="21.2.0",
            project_name="YouTube_Ep_42",
            timeline_name="Timeline 1_SilenceCut",
            timeline_fps=24.0,
        )
    )

    inspect_payload = {
        "project_name": "YouTube_Ep_42",
        "project_unique_id": "aaaa1111-bbbb-2222-cccc-3333dddd4444",
        "timeline_count": 2,
        "timeline_names": ["Timeline 1", "Timeline 1_SilenceCut"],
        "media_pool_clip_count": 14,
        "media_pool_folder_count": 3,
        "render_job_count": 1,
        "cache_clip_path": str(tmp_path / "CacheClip"),
    }
    clean_payload = {
        "project_name": "YouTube_Ep_42",
        "project_unique_id": "aaaa1111-bbbb-2222-cccc-3333dddd4444",
        "timeline_name": "",
        "cache_clip_path": str(tmp_path / "CacheClip"),
        "deleted_timelines": 2,
        "remaining_timelines": 0,
        "deleted_clips": 14,
        "remaining_clips": 0,
        "deleted_folders": 3,
        "remaining_folders": 0,
        "deleted_render_jobs": 1,
        "remaining_render_jobs": 0,
        "project_settings_preserved": True,
        "project_saved": True,
    }

    client = TestClient(app)

    with patch.object(
        bridge_manager,
        "execute_command",
        new=AsyncMock(side_effect=[inspect_payload, clean_payload]),
    ):
        prev_resp = client.get("/api/cleanup/preview")
        assert prev_resp.status_code == 200
        prev_data = prev_resp.json()
        assert prev_data["resolve"]["connected"] is True
        assert prev_data["resolve"]["timeline_count"] == 2
        assert prev_data["resolve"]["media_pool_clip_count"] == 14

        exec_resp = client.post(
            "/api/cleanup/execute",
            json={
                "confirm": True,
                "clean_resolve_project": True,
                "clean_project_cache": False,
                "clean_all_resolve_cache": False,
                "clean_project_media": False,
                "clean_shared_media": False,
                "clean_temp_files": False,
            },
        )
        assert exec_resp.status_code == 200
        exec_data = exec_resp.json()
        assert exec_data["ok"] is True
        assert exec_data["project_settings_preserved"] is True
        assert exec_data["raw_footage_untouched"] is True
        assert exec_data["resolve"]["deleted_timelines"] == 2
        assert exec_data["resolve"]["remaining_timelines"] == 0
        # Timeline name in bridge status should now be cleared
        assert bridge_manager.status()["timeline_name"] == ""
