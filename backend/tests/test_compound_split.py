"""TDD tests for Track Split & Compound (V2 -> V3 Duplicate + Native Compound/Fusion Clips)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.bridge.manager import bridge_manager
from app.core.compound_split_engine import (
    compute_compound_split_plan,
    load_compound_split_settings,
    resolve_compound_name,
    save_compound_split_settings,
)
from app.core.compound_split_schemas import (
    CompoundSplitSettings,
    CompoundTrackSummary,
)
from app.core.workflow_engine import WORKFLOW_FEATURE_REGISTRY
from app.main import app


# ---------------------------------------------------------------------------
# 1. Settings Persistence
# ---------------------------------------------------------------------------


def test_compound_split_settings_defaults_and_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_file = tmp_path / "compound_split_settings.json"
    monkeypatch.setenv("SILENCECUT_COMPOUND_SPLIT_SETTINGS_PATH", str(settings_file))

    initial = load_compound_split_settings()
    assert initial.source_track == 2
    assert initial.target_track == 3
    assert initial.source_name == "macOS_screen"
    assert initial.target_name == "facecam"
    assert initial.clip_type == "compound"
    assert initial.duplicate_to_target is True
    assert initial.wrap_source is True
    assert initial.wrap_target is True
    assert initial.append_timeline_prefix is False

    saved = save_compound_split_settings(
        CompoundSplitSettings(
            source_track=2,
            target_track=3,
            source_name="Screen_Main",
            target_name="Facecam_Main",
            clip_type="fusion",
            duplicate_to_target=True,
            wrap_source=True,
            wrap_target=True,
            append_timeline_prefix=True,
        )
    )
    assert settings_file.exists()
    assert saved.source_name == "Screen_Main"
    assert saved.clip_type == "fusion"

    reloaded = load_compound_split_settings()
    assert reloaded.source_name == "Screen_Main"
    assert reloaded.target_name == "Facecam_Main"
    assert reloaded.clip_type == "fusion"
    assert reloaded.append_timeline_prefix is True


# ---------------------------------------------------------------------------
# 2. Compound Clip Naming & Collision Resolution
# ---------------------------------------------------------------------------


def test_resolve_compound_name_prefix_and_collision_handling() -> None:
    assert (
        resolve_compound_name(
            "macOS_screen", timeline_name="Ep01", append_prefix=False, existing_names=[]
        )
        == "macOS_screen"
    )
    assert (
        resolve_compound_name(
            "macOS_screen", timeline_name="Ep01 Cut", append_prefix=True, existing_names=[]
        )
        == "Ep01_Cut_macOS_screen"
    )
    assert (
        resolve_compound_name(
            "macOS_screen",
            timeline_name="Ep01",
            append_prefix=False,
            existing_names=["macOS_screen", "macOS_screen_2"],
        )
        == "macOS_screen_3"
    )


# ---------------------------------------------------------------------------
# 3. Split & Compound Plan + Re-Run Safety
# ---------------------------------------------------------------------------


def test_compute_compound_split_plan_normal_v2_clips() -> None:
    tracks = [
        CompoundTrackSummary(track_index=1, clip_count=5, clip_names=["macOS Wallpaper 20s Loop"], is_locked=True),
        CompoundTrackSummary(track_index=2, clip_count=14, clip_names=["Rec_3840x1080.mov"], is_locked=False),
    ]
    plan = compute_compound_split_plan(
        tracks,
        settings=CompoundSplitSettings(),
        timeline_name="Main",
        existing_pool_names=[],
    )
    assert plan.can_run is True
    assert plan.will_duplicate is True
    assert plan.will_wrap_source is True
    assert plan.will_wrap_target is True
    assert plan.source_already_compound is False
    assert plan.target_already_compound is False
    assert plan.resolved_source_name == "macOS_screen"
    assert plan.resolved_target_name == "facecam"


def test_compute_compound_split_plan_rerun_safety_skips_already_compounded() -> None:
    tracks = [
        CompoundTrackSummary(track_index=1, clip_count=5, clip_names=["Wallpaper"], is_locked=True),
        CompoundTrackSummary(
            track_index=2,
            clip_count=1,
            clip_names=["macOS_screen"],
            has_compound_clip=True,
            is_locked=False,
        ),
        CompoundTrackSummary(
            track_index=3,
            clip_count=1,
            clip_names=["facecam"],
            has_compound_clip=True,
            is_locked=False,
        ),
    ]
    plan = compute_compound_split_plan(
        tracks,
        settings=CompoundSplitSettings(),
        timeline_name="Main",
        existing_pool_names=["macOS_screen", "facecam"],
    )
    assert plan.source_already_compound is True
    assert plan.target_already_compound is True
    assert plan.will_duplicate is False
    assert plan.will_wrap_source is False
    assert plan.will_wrap_target is False


def test_compute_compound_split_plan_empty_source_cannot_run() -> None:
    tracks = [
        CompoundTrackSummary(track_index=1, clip_count=3, clip_names=["Wallpaper"], is_locked=True),
        CompoundTrackSummary(track_index=2, clip_count=0, clip_names=[], is_locked=False),
    ]
    plan = compute_compound_split_plan(
        tracks,
        settings=CompoundSplitSettings(),
        timeline_name="Main",
        existing_pool_names=[],
    )
    assert plan.can_run is False


# ---------------------------------------------------------------------------
# 4. FastAPI Endpoints & Workflow Studio Integration
# ---------------------------------------------------------------------------


def test_compound_split_routes_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_file = tmp_path / "compound_split_settings.json"
    monkeypatch.setenv("SILENCECUT_COMPOUND_SPLIT_SETTINGS_PATH", str(settings_file))
    client = TestClient(app)

    put_res = client.put(
        "/api/compound-split/settings",
        json={"source_name": "macOS_screen", "target_name": "facecam", "source_track": 2, "target_track": 3},
    )
    assert put_res.status_code == 200
    assert put_res.json()["source_name"] == "macOS_screen"

    monkeypatch.setattr(bridge_manager, "is_connected", lambda: False)
    off = client.get("/api/compound-split/context")
    assert off.status_code == 200
    assert off.json()["connected"] is False

    monkeypatch.setattr(bridge_manager, "is_connected", lambda: True)
    ctx_mock = AsyncMock(
        return_value={
            "project_name": "TutorialProj",
            "timeline_name": "Cut_v1",
            "timeline_fps": 30.0,
            "video_track_count": 2,
            "tracks": [
                {"track_index": 1, "clip_count": 4, "clip_names": ["Wallpaper"], "is_locked": True, "has_compound_clip": True, "has_fusion_clip": False},
                {"track_index": 2, "clip_count": 12, "clip_names": ["Dual_3840x1080.mov"], "is_locked": False, "has_compound_clip": False, "has_fusion_clip": False},
            ],
            "compound_clips": [
                {
                    "media_id": "cc1",
                    "name": "Wallpaper",
                    "clip_type": "Compound",
                    "location": "media_pool",
                    "bin_path": "Master/Assets",
                    "duration_sec": 20.0,
                    "fps": 30.0,
                    "width": 1920,
                    "height": 1080,
                }
            ],
        }
    )
    monkeypatch.setattr(bridge_manager, "execute_command", ctx_mock)

    on = client.get("/api/compound-split/context")
    assert on.status_code == 200
    body = on.json()
    assert body["connected"] is True
    assert body["plan"]["can_run"] is True
    assert body["plan"]["resolved_source_name"] == "macOS_screen"
    assert body["plan"]["resolved_target_name"] == "facecam"
    assert len(body["compound_clips"]) == 1

    apply_mock = AsyncMock(
        return_value={
            "duplicated_clips": 12,
            "source_wrapped": True,
            "target_wrapped": True,
            "source_compound_name": "macOS_screen",
            "target_compound_name": "facecam",
            "clip_type": "compound",
            "skipped_existing": False,
            "project_saved": True,
        }
    )
    monkeypatch.setattr(bridge_manager, "execute_command", apply_mock)
    apply_res = client.post(
        "/api/compound-split/apply",
        json={
            "source_track": 2,
            "target_track": 3,
            "source_name": "macOS_screen",
            "target_name": "facecam",
            "clip_type": "compound",
            "duplicate_to_target": True,
            "wrap_source": True,
            "wrap_target": True,
        },
    )
    assert apply_res.status_code == 200
    assert apply_res.json()["duplicated_clips"] == 12
    assert apply_res.json()["source_compound_name"] == "macOS_screen"
    assert apply_res.json()["target_compound_name"] == "facecam"
    action_name, payload = apply_mock.call_args.args
    assert action_name == "apply_compound_split"
    assert payload["videoOnly"] is True
    assert payload["sourceTrack"] == 2
    assert payload["targetTrack"] == 3

    rem_mock = AsyncMock(
        return_value={
            "removed_clips": 1,
            "target_track": 3,
            "project_saved": True,
        }
    )
    monkeypatch.setattr(bridge_manager, "execute_command", rem_mock)
    rem_res = client.post("/api/compound-split/remove", json={"target_track": 3})
    assert rem_res.status_code == 200
    assert rem_res.json()["removed_clips"] == 1


def test_compound_split_registered_and_autoruns_in_workflow_studio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = {f.feature_id: f for f in WORKFLOW_FEATURE_REGISTRY}
    assert "compound_split" in ids
    meta = ids["compound_split"]
    assert meta.execution_mode == "auto"
    assert meta.supports_remove is True
    assert meta.default_track_index == 2

    monkeypatch.setenv("SILENCECUT_WORKFLOWS_PATH", str(tmp_path / "workflows.json"))
    monkeypatch.setenv("SILENCECUT_WORKFLOW_HISTORY_PATH", str(tmp_path / "workflow_history.json"))
    monkeypatch.setenv("SILENCECUT_COMPOUND_SPLIT_SETTINGS_PATH", str(tmp_path / "cs_settings.json"))
    monkeypatch.setattr(bridge_manager, "is_connected", lambda: True)

    calls: list[tuple[str, dict]] = []

    async def fake_exec(action: str, payload: dict):
        calls.append((action, payload))
        if action == "apply_compound_split":
            return {
                "duplicated_clips": 8,
                "source_wrapped": True,
                "target_wrapped": True,
                "source_compound_name": payload["sourceName"],
                "target_compound_name": payload["targetName"],
                "clip_type": payload["clipType"],
                "skipped_existing": False,
                "project_saved": True,
            }
        if action == "remove_compound_split":
            return {"removed_clips": 1, "target_track": payload["targetTrack"], "project_saved": True}
        raise AssertionError(f"Unexpected action: {action}")

    monkeypatch.setattr(bridge_manager, "execute_command", fake_exec)

    client = TestClient(app)
    wf = client.post("/api/workflows", json={"name": "Split Screen + Facecam"}).json()
    wf_id = wf["id"]
    client.post(
        f"/api/workflows/{wf_id}/steps",
        json={
            "feature_id": "compound_split",
            "label": "Duplicate & Compound (V2 → V3)",
            "params": {
                "source_track": 2,
                "target_track": 3,
                "source_name": "macOS_screen",
                "target_name": "facecam",
                "clip_type": "compound",
                "duplicate_to_target": True,
                "wrap_source": True,
                "wrap_target": True,
            },
        },
    )

    run_res = client.post(f"/api/workflows/{wf_id}/run", json={"workflow_id": wf_id})
    assert run_res.status_code == 200
    assert run_res.json()["status"] == "completed"
    assert calls[0][0] == "apply_compound_split"

    undo_res = client.post(f"/api/workflows/{wf_id}/undo")
    assert undo_res.status_code == 200
    assert undo_res.json()["steps_processed"] == 1
    assert calls[1][0] == "remove_compound_split"
