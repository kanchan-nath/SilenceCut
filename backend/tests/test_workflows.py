"""TDD test suite for Global Custom Workflows (persistence, 20-feature catalog, runner, retry, undo/redo/remove)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.workflow_engine import (
    WORKFLOW_FEATURE_REGISTRY,
    create_workflow,
    delete_workflow,
    duplicate_workflow,
    list_workflows,
    reorder_workflow_steps,
    remove_workflow_step_from_def,
    run_workflow,
    undo_workflow_run,
    redo_workflow_run,
    remove_workflow_effects,
    upsert_workflow_step,
)
from app.core.workflow_schemas import (
    WorkflowCreateRequest,
    WorkflowRunRequest,
    WorkflowStepUpsertRequest,
)
from app.main import app


def test_workflow_catalog_lists_all_20_features_dynamically():
    expected_ids = {
        "silence",
        "speed",
        "facecam",
        "dynamic_zoom",
        "frame_mask",
        "voice",
        "audio_fx",
        "captions",
        "broll",
        "markings",
        "transitions",
        "sfx",
        "bgm",
        "audio_master",
        "kinetic",
        "motion_graphics",
        "eclipse",
        "image_anim",
        "auto_images",
        "screen_focus",
    }
    actual_ids = {item.feature_id for item in WORKFLOW_FEATURE_REGISTRY}
    assert expected_ids.issubset(actual_ids)
    by_id = {item.feature_id: item for item in WORKFLOW_FEATURE_REGISTRY}
    assert by_id["frame_mask"].execution_mode == "auto"
    assert by_id["frame_mask"].supports_remove is True
    assert by_id["dynamic_zoom"].execution_mode == "auto"
    assert by_id["dynamic_zoom"].supports_remove is True
    assert by_id["screen_focus"].execution_mode == "interactive"
    assert by_id["screen_focus"].supports_remove is True


def test_workflow_crud_persists_globally_across_reloads(tmp_path: Path):
    store_path = tmp_path / "workflows.json"
    wf = create_workflow(
        WorkflowCreateRequest(
            name="Facecam Spotlight",
            description="macOS Frame + Subtle Breathe Zoom",
            range_mode="marked_range",
        ),
        store_path=store_path,
    )
    assert store_path.is_file()
    assert wf.name == "Facecam Spotlight"
    assert wf.range_mode == "marked_range"

    reloaded = list_workflows(store_path=store_path)
    assert len(reloaded) == 1
    assert reloaded[0].id == wf.id

    dup = duplicate_workflow(wf.id, store_path=store_path)
    assert dup.id != wf.id
    assert "Copy" in dup.name
    assert len(list_workflows(store_path=store_path)) == 2

    assert delete_workflow(dup.id, store_path=store_path) is True
    assert len(list_workflows(store_path=store_path)) == 1


def test_workflow_step_upsert_reorder_and_delete(tmp_path: Path):
    store_path = tmp_path / "workflows.json"
    wf = create_workflow(WorkflowCreateRequest(name="Two-Step Combo"), store_path=store_path)

    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="frame_mask",
            range_mode="marked_range",
            track_index=3,
            summary="V3 · macOS Screen · Pop-in 0.35s / Pop-out 0.0s",
            params={
                "track_index": 3,
                "params": {"pop_in_sec": 0.35, "pop_out_sec": 0.0},
            },
        ),
        store_path=store_path,
    )
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="dynamic_zoom",
            range_mode="marked_range",
            track_index=3,
            summary="V3 · Subtle Breathe · Start Delay 0.0s",
            params={
                "track_index": 3,
                "params": {"pattern": "continuous_breathe", "start_delay_sec": 0.0},
            },
        ),
        store_path=store_path,
    )
    assert [s.feature_id for s in wf.steps] == ["frame_mask", "dynamic_zoom"]

    # Reorder steps
    step_ids_reversed = [wf.steps[1].id, wf.steps[0].id]
    wf = reorder_workflow_steps(wf.id, step_ids_reversed, store_path=store_path)
    assert [s.feature_id for s in wf.steps] == ["dynamic_zoom", "frame_mask"]

    # Update existing step in place
    updated = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            step_id=wf.steps[1].id,
            feature_id="frame_mask",
            range_mode="entire_track",
            track_index=2,
            summary="Updated V2",
            params={"track_index": 2, "params": {"pop_in_sec": 0.4, "pop_out_sec": 0.0}},
        ),
        store_path=store_path,
    )
    assert updated.steps[1].track_index == 2
    assert updated.steps[1].range_mode == "entire_track"

    # Delete first step
    after_del = remove_workflow_step_from_def(wf.id, updated.steps[0].id, store_path=store_path)
    assert len(after_del.steps) == 1
    assert after_del.steps[0].feature_id == "frame_mask"


@pytest.mark.anyio
async def test_run_workflow_executes_frame_mask_then_dynamic_zoom_in_order_with_range_override(
    tmp_path: Path,
):
    store_path = tmp_path / "workflows.json"
    history_path = tmp_path / "workflow_history.json"
    wf = create_workflow(
        WorkflowCreateRequest(name="Facecam Spotlight", range_mode="marked_range"),
        store_path=store_path,
    )
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="frame_mask",
            range_mode="entire_track",
            track_index=3,
            params={
                "track_index": 3,
                "scope": "entire_track",
                "params": {
                    "shape_type": "rounded_rect",
                    "pop_in_sec": 0.35,
                    "pop_out_sec": 0.0,
                },
            },
        ),
        store_path=store_path,
    )
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="dynamic_zoom",
            range_mode="entire_track",
            track_index=3,
            params={
                "track_index": 3,
                "scope": "entire_track",
                "params": {
                    "pattern": "continuous_breathe",
                    "min_zoom": 1.0,
                    "max_zoom": 1.08,
                    "start_delay_sec": 0.0,
                },
            },
        ),
        store_path=store_path,
    )

    bridge_calls: list[tuple[str, dict]] = []

    async def fake_execute(action: str, payload: dict):
        bridge_calls.append((action, dict(payload)))
        return {
            "applied_clips": 1,
            "skipped_clips": 0,
            "scoped_to_mark_in_out": bool(payload.get("useMarkInOut")),
            "timeline_name": "Timeline 1",
            "applied_items": [],
        }

    with (
        patch("app.api.frame_mask_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.frame_mask_routes.bridge_manager.status", return_value={"timeline_fps": 24.0}),
        patch("app.api.frame_mask_routes.bridge_manager.execute_command", side_effect=fake_execute),
        patch("app.api.dynamic_zoom_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.dynamic_zoom_routes.bridge_manager.status", return_value={"timeline_fps": 24.0}),
        patch("app.api.dynamic_zoom_routes.bridge_manager.execute_command", side_effect=fake_execute),
    ):
        res = await run_workflow(
            WorkflowRunRequest(
                workflow_id=wf.id,
                range_mode_override="marked_range",
                mark_in_sec=5.0,
                mark_out_sec=12.0,
            ),
            store_path=store_path,
            history_path=history_path,
        )

    assert res.status == "completed"
    assert len(res.steps) == 2
    assert [c[0] for c in bridge_calls] == ["apply_frame_mask", "apply_dynamic_zoom"]
    # Workflow-level marked_range override forced both steps into Mark In/Out mode
    assert bridge_calls[0][1]["useMarkInOut"] is True
    assert bridge_calls[0][1]["markInSec"] == 5.0
    assert bridge_calls[0][1]["markOutSec"] == 12.0
    assert bridge_calls[0][1]["popInSec"] == 0.35
    assert bridge_calls[0][1]["popOutSec"] == 0.0
    assert bridge_calls[1][1]["useMarkInOut"] is True
    assert bridge_calls[1][1]["startDelaySec"] == 0.0
    assert res.can_undo is True
    assert res.can_redo is False


@pytest.mark.anyio
async def test_run_workflow_stops_on_failure_and_supports_retry_from_failed_step(tmp_path: Path):
    store_path = tmp_path / "workflows.json"
    history_path = tmp_path / "workflow_history.json"
    wf = create_workflow(WorkflowCreateRequest(name="Retry Test"), store_path=store_path)
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="frame_mask",
            track_index=3,
            params={"track_index": 3, "params": {"pop_in_sec": 0.35, "pop_out_sec": 0.0}},
        ),
        store_path=store_path,
    )
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="dynamic_zoom",
            track_index=3,
            params={"track_index": 3, "params": {"pattern": "continuous_breathe", "start_delay_sec": 0.0}},
        ),
        store_path=store_path,
    )

    attempt = {"count": 0}
    calls: list[str] = []

    async def flaky_execute(action: str, payload: dict):
        calls.append(action)
        if action == "apply_dynamic_zoom" and attempt["count"] == 0:
            attempt["count"] += 1
            raise RuntimeError("No clips found in marked range")
        return {"applied_clips": 1, "skipped_clips": 0, "scoped_to_mark_in_out": True}

    with (
        patch("app.api.frame_mask_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.frame_mask_routes.bridge_manager.status", return_value={"timeline_fps": 24.0}),
        patch("app.api.frame_mask_routes.bridge_manager.execute_command", side_effect=flaky_execute),
        patch("app.api.dynamic_zoom_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.dynamic_zoom_routes.bridge_manager.status", return_value={"timeline_fps": 24.0}),
        patch("app.api.dynamic_zoom_routes.bridge_manager.execute_command", side_effect=flaky_execute),
    ):
        failed = await run_workflow(
            WorkflowRunRequest(workflow_id=wf.id),
            store_path=store_path,
            history_path=history_path,
        )
        assert failed.status == "failed"
        assert failed.failed_step_index == 1
        assert failed.steps[0].status == "completed"
        assert failed.steps[1].status == "failed"

        calls.clear()
        retried = await run_workflow(
            WorkflowRunRequest(workflow_id=wf.id, start_from_step_index=1),
            store_path=store_path,
            history_path=history_path,
        )
        assert retried.status == "completed"
        assert calls == ["apply_dynamic_zoom"]


@pytest.mark.anyio
async def test_workflow_undo_redo_and_remove_reverse_and_reapply_steps(tmp_path: Path):
    store_path = tmp_path / "workflows.json"
    history_path = tmp_path / "workflow_history.json"
    wf = create_workflow(WorkflowCreateRequest(name="Undoable Combo"), store_path=store_path)
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="frame_mask",
            track_index=3,
            params={"track_index": 3, "params": {"pop_in_sec": 0.35, "pop_out_sec": 0.0}},
        ),
        store_path=store_path,
    )
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="dynamic_zoom",
            track_index=3,
            params={"track_index": 3, "params": {"pattern": "continuous_breathe", "start_delay_sec": 0.0}},
        ),
        store_path=store_path,
    )

    actions: list[str] = []

    async def fake_execute(action: str, payload: dict):
        actions.append(action)
        return {"applied_clips": 1, "removed_clips": 1, "skipped_clips": 0, "scoped_to_mark_in_out": True}

    with (
        patch("app.api.frame_mask_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.frame_mask_routes.bridge_manager.status", return_value={"timeline_fps": 24.0}),
        patch("app.api.frame_mask_routes.bridge_manager.execute_command", side_effect=fake_execute),
        patch("app.api.dynamic_zoom_routes.bridge_manager.is_connected", return_value=True),
        patch("app.api.dynamic_zoom_routes.bridge_manager.status", return_value={"timeline_fps": 24.0}),
        patch("app.api.dynamic_zoom_routes.bridge_manager.execute_command", side_effect=fake_execute),
    ):
        run_res = await run_workflow(
            WorkflowRunRequest(workflow_id=wf.id),
            store_path=store_path,
            history_path=history_path,
        )
        assert run_res.status == "completed"
        assert actions == ["apply_frame_mask", "apply_dynamic_zoom"]

        # Undo must remove in STRICT REVERSE order (Dynamic Zoom first, then Frame & Mask)
        actions.clear()
        undo_res = await undo_workflow_run(
            wf.id, store_path=store_path, history_path=history_path
        )
        assert undo_res.action == "undo"
        assert undo_res.steps_processed == 2
        assert actions == ["remove_dynamic_zoom", "remove_frame_mask"]
        assert undo_res.can_undo is False
        assert undo_res.can_redo is True

        # Redo must reapply in FORWARD order
        actions.clear()
        redo_res = await redo_workflow_run(
            wf.id, store_path=store_path, history_path=history_path
        )
        assert redo_res.action == "redo"
        assert redo_res.steps_processed == 2
        assert actions == ["apply_frame_mask", "apply_dynamic_zoom"]
        assert redo_res.can_undo is True
        assert redo_res.can_redo is False

        # Explicit Remove clears all removable workflow effects in reverse order
        actions.clear()
        rem_res = await remove_workflow_effects(
            wf.id,
            range_mode_override="marked_range",
            store_path=store_path,
            history_path=history_path,
        )
        assert rem_res.action == "remove"
        assert actions == ["remove_dynamic_zoom", "remove_frame_mask"]


@pytest.mark.anyio
async def test_interactive_step_pauses_workflow_and_returns_saved_params(tmp_path: Path):
    store_path = tmp_path / "workflows.json"
    history_path = tmp_path / "workflow_history.json"
    wf = create_workflow(WorkflowCreateRequest(name="Mixed Interactive"), store_path=store_path)
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="screen_focus",
            track_index=2,
            params={"track_index": 2, "zoom": 1.6},
        ),
        store_path=store_path,
    )

    res = await run_workflow(
        WorkflowRunRequest(workflow_id=wf.id),
        store_path=store_path,
        history_path=history_path,
    )
    assert res.status == "paused"
    assert res.paused_step_index == 0
    assert res.steps[0].status == "paused_interactive"
    assert res.steps[0].detail.get("params", {}).get("zoom") == 1.6


def test_fastapi_workflow_endpoints_end_to_end(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SILENCECUT_WORKFLOWS_PATH", str(tmp_path / "workflows.json"))
    monkeypatch.setenv("SILENCECUT_WORKFLOW_HISTORY_PATH", str(tmp_path / "history.json"))
    client = TestClient(app)

    cat_res = client.get("/api/workflows/catalog")
    assert cat_res.status_code == 200
    assert len(cat_res.json()) >= 20

    create_res = client.post(
        "/api/workflows",
        json={"name": "My Facecam Combo", "range_mode": "marked_range"},
    )
    assert create_res.status_code == 200
    wf_id = create_res.json()["id"]

    step_res = client.post(
        f"/api/workflows/{wf_id}/steps",
        json={
            "feature_id": "frame_mask",
            "range_mode": "marked_range",
            "track_index": 3,
            "summary": "V3 · Pop-in 0.35s",
            "params": {"track_index": 3, "params": {"pop_in_sec": 0.35, "pop_out_sec": 0.0}},
        },
    )
    assert step_res.status_code == 200
    assert len(step_res.json()["steps"]) == 1

    list_res = client.get("/api/workflows")
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1


@pytest.mark.anyio
async def test_run_workflow_speed_step_passes_tracks_scope_and_returns_new_timeline_name(
    tmp_path: Path,
):
    from app.core.speed_schemas import SpeedApplyResponse

    store_path = tmp_path / "workflows.json"
    history_path = tmp_path / "workflow_history.json"
    wf = create_workflow(
        WorkflowCreateRequest(name="Speed Preset Run", range_mode="step_default"),
        store_path=store_path,
    )
    wf = upsert_workflow_step(
        wf.id,
        WorkflowStepUpsertRequest(
            feature_id="speed",
            range_mode="entire_track",
            track_index=2,
            summary="1.5x · V2 / A2 · entire_timeline",
            params={
                "speed_factor": 1.5,
                "scope": "entire_timeline",
                "video_track_index": 2,
                "audio_track_index": 2,
                "new_timeline_name": "Fast Cut",
            },
        ),
        store_path=store_path,
    )

    captured = {}

    async def fake_apply_speed(req):
        captured["req"] = req
        return SpeedApplyResponse(
            source_timeline="Timeline 1",
            new_timeline_name="Fast Cut",
            speed_factor=req.speed_factor,
            scope=req.scope,
            video_track_index=req.video_track_index,
            audio_track_index=req.audio_track_index,
            original_duration_sec=60.0,
            new_duration_sec=40.0,
            time_saved_sec=20.0,
            retimed_video_clips=4,
            retimed_audio_clips=4,
            split_clips=0,
            scoped_to_mark_in_out=False,
            otio_path="/tmp/test.otio",
            message="Applied 1.5x speed",
        )

    with patch("app.api.speed_routes.apply_speed_change", side_effect=fake_apply_speed):
        res = await run_workflow(
            WorkflowRunRequest(workflow_id=wf.id),
            store_path=store_path,
            history_path=history_path,
        )

    assert res.status == "completed"
    assert captured["req"].speed_factor == 1.5
    assert captured["req"].scope == "entire_timeline"
    assert captured["req"].video_track_index == 2
    assert captured["req"].audio_track_index == 2
    assert captured["req"].new_timeline_name == "Fast Cut"
    assert res.steps[0].detail.get("timeline_name") == "Fast Cut"


def test_all_22_features_step_presets_roundtrip_persist(tmp_path: Path):
    store_path = tmp_path / "workflows.json"
    assert len(WORKFLOW_FEATURE_REGISTRY) == 22

    wf = create_workflow(
        WorkflowCreateRequest(name="All 22 Presets", range_mode="step_default"),
        store_path=store_path,
    )

    for idx, feat in enumerate(WORKFLOW_FEATURE_REGISTRY, start=1):
        custom_params = {
            "feature_marker": feat.feature_id,
            "track_index": (idx % 4) + 1,
            "nested": {"enabled": True, "strength": idx * 0.5},
        }
        wf = upsert_workflow_step(
            wf.id,
            WorkflowStepUpsertRequest(
                feature_id=feat.feature_id,
                range_mode="marked_range" if idx % 2 == 0 else "entire_track",
                track_index=(idx % 4) + 1,
                summary=f"Preset {feat.feature_id}",
                params=custom_params,
            ),
            store_path=store_path,
        )

    reloaded = list_workflows(store_path=store_path)
    assert len(reloaded) == 1
    steps = reloaded[0].steps
    assert len(steps) == 22
    for idx, (feat, step) in enumerate(zip(WORKFLOW_FEATURE_REGISTRY, steps), start=1):
        assert step.feature_id == feat.feature_id
        assert step.track_index == (idx % 4) + 1
        assert step.params["feature_marker"] == feat.feature_id
        assert step.params["nested"] == {"enabled": True, "strength": idx * 0.5}
