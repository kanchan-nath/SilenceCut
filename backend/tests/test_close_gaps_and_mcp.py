"""Tests for in-place Close Gaps & Stack and upgraded Antigravity MCP silence tools."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.bridge.manager import bridge_manager
from app.main import app
from app.mcp_server import SilenceCutMCPServer
from app.models.schemas import BridgeRegisterRequest


def test_close_gaps_api_success():
    bridge_manager.reset_for_tests()
    bridge_manager.register(
        BridgeRegisterRequest(
            product="DaVinci Resolve",
            version="21.2.0",
            project_name="DemoProject",
            timeline_name="Timeline 1_SilenceCut",
            timeline_fps=24.0,
        )
    )

    lua_result = {
        "project_name": "DemoProject",
        "timeline_name": "Timeline 1_SilenceCut",
        "timeline_fps": 24.0,
        "clips_total": 8,
        "stacked_clips": 8,
        "gaps_found": 3,
        "removed_gap_frames": 144,
        "removed_gap_sec": 6.0,
        "already_clean": False,
        "project_saved": True,
    }

    client = TestClient(app)
    with patch.object(
        bridge_manager,
        "execute_command",
        new=AsyncMock(return_value=lua_result),
    ) as mock_exec:
        resp = client.post("/api/silence/close-gaps", json={})

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["gaps_found"] == 3
    assert data["removed_gap_sec"] == 6.0
    assert data["stacked_clips"] == 8
    mock_exec.assert_awaited_once_with(
        "close_timeline_gaps",
        payload={
            "videoTrackIndex": 1,
            "audioTrackIndex": 1,
            "useMarkInOut": False,
            "markInSec": None,
            "markOutSec": None,
        },
        timeout_sec=120.0,
    )


def test_close_gaps_api_returns_503_when_bridge_offline():
    bridge_manager.reset_for_tests()
    client = TestClient(app)
    resp = client.post("/api/silence/close-gaps", json={})
    assert resp.status_code == 503


def test_mcp_cut_silences_forwards_all_tuning_params_and_returns_diagnostics():
    mock_client = MagicMock()
    mock_client.post.return_value = {
        "job_id": "job123",
        "timeline_name": "Ep1",
        "fps": 30.0,
        "duration_sec": 120.0,
        "kept_duration_sec": 84.5,
        "removed_silence_sec": 35.5,
        "kept_segments": [{"index": 0}],
        "mode_used": "vad_fast",
        "fallback_reason": None,
        "effective_noise_floor_db": -38.4,
        "emotional_beats_count": 4,
        "breaths_removed_count": 9,
        "fillers_removed_count": 2,
        "pause_decisions": [
            {"index": 0, "start_sec": 3.2, "end_sec": 4.1, "duration_sec": 0.9, "action": "cut"}
        ],
    }

    server = SilenceCutMCPServer(client=mock_client)
    res = server._tool_cut_silences(
        {
            "apply": False,
            "mode": "vad_fast",
            "preset": "custom",
            "auto_noise_floor": False,
            "noise_floor_db": -40.0,
            "vad_threshold": 0.62,
            "min_silence_ms": 180,
            "min_speech_ms": 120,
            "margin_before_ms": 30,
            "margin_after_ms": 50,
            "crossfade_frames": 2,
            "suppress_breaths": True,
            "prevent_margin_merge": True,
            "preserve_emotional_beats": True,
            "emotional_beat_ms": 250,
            "remove_fillers": True,
        }
    )

    assert res["applied"] is False
    assert res["effective_noise_floor_db"] == -38.4
    assert res["emotional_beats_count"] == 4
    assert res["breaths_removed_count"] == 9
    assert res["fillers_removed_count"] == 2
    assert res["pause_decisions_total"] == 1
    assert len(res["pause_decisions"]) == 1

    # Verify all custom parameters reached /api/silence/analyze
    call_args = mock_client.post.call_args
    assert call_args[0][0] == "/api/silence/analyze"
    sent_params = call_args[0][1]["params"]
    assert sent_params["vad_threshold"] == 0.62
    assert sent_params["margin_before_ms"] == 30
    assert sent_params["margin_after_ms"] == 50
    assert sent_params["emotional_beat_ms"] == 250
    assert sent_params["crossfade_frames"] == 2


def test_mcp_close_gaps_calls_close_gaps_endpoint():
    mock_client = MagicMock()
    mock_client.post.return_value = {
        "status": "ok",
        "timeline_name": "Ep1_SilenceCut",
        "gaps_found": 2,
        "removed_gap_sec": 4.5,
        "stacked_clips": 11,
        "already_clean": False,
    }
    server = SilenceCutMCPServer(client=mock_client)
    res = server._tool_close_gaps({})
    assert res["gaps_found"] == 2
    mock_client.post.assert_called_once_with("/api/silence/close-gaps", {}, timeout_sec=120.0)
