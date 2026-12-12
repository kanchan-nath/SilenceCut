"""Comprehensive unit & stdio integration tests for the SilenceCut MCP server."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from app.mcp_server import (
    SERVER_NAME,
    TOOL_DEFINITIONS,
    SilenceCutAPIError,
    SilenceCutMCPServer,
)


class FakeSilenceCutClient:
    """In-memory mock of SilenceCutClient recording all calls and returning canned responses."""

    def __init__(self, responses: dict[tuple[str, str], Any] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def get(self, path: str, timeout_sec: float | None = None) -> Any:
        self.calls.append(("GET", path, None))
        return self._resolve("GET", path)

    def post(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout_sec: float | None = None,
    ) -> Any:
        self.calls.append(("POST", path, payload))
        return self._resolve("POST", path)

    def _resolve(self, method: str, path: str) -> Any:
        key = (method, path)
        if key not in self.responses:
            raise SilenceCutAPIError(f"Unexpected call: {method} {path}", status_code=404)
        val = self.responses[key]
        if isinstance(val, Exception):
            raise val
        return val


def _call_tool(server: SilenceCutMCPServer, name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, Any]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
    )
    assert resp is not None
    assert "result" in resp
    result = resp["result"]
    text = result["content"][0]["text"]
    if result["isError"]:
        return True, text
    return False, json.loads(text)


# ---------------------------------------------------------------------------
# Protocol handshake & schema tests
# ---------------------------------------------------------------------------


def test_mcp_initialize_and_ping() -> None:
    server = SilenceCutMCPServer(client=FakeSilenceCutClient())
    init_resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        }
    )
    assert init_resp is not None
    assert init_resp["result"]["protocolVersion"] == "2025-03-26"
    assert init_resp["result"]["serverInfo"]["name"] == SERVER_NAME
    assert "tools" in init_resp["result"]["capabilities"]

    # Notification must return None (no stdout response)
    notif_resp = server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif_resp is None

    ping_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_tools_list_schemas_are_valid() -> None:
    server = SilenceCutMCPServer(client=FakeSilenceCutClient())
    resp = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert resp is not None
    tools = resp["result"]["tools"]
    assert len(tools) == len(TOOL_DEFINITIONS) == 16
    names = {t["name"] for t in tools}
    assert "silencecut_grade_facecam" in names
    assert "silencecut_generate_motion_broll" in names
    assert {
        "silencecut_health",
        "silencecut_get_timeline",
        "silencecut_transcribe",
        "silencecut_get_playhead",
        "silencecut_cut_silences",
        "silencecut_close_gaps",
        "silencecut_add_captions",
        "silencecut_auto_sfx",
        "silencecut_place_broll",
        "silencecut_add_marking",
        "silencecut_master_audio",
        "silencecut_grade_facecam",
        "silencecut_master_voice",
        "silencecut_generate_motion_broll",
        "silencecut_clean_project",
        "silencecut_api_request",
    } == names
    for tool in tools:
        assert tool["description"]
        assert tool["inputSchema"]["type"] == "object"
        assert "properties" in tool["inputSchema"]


def test_unknown_method_and_unknown_tool_return_jsonrpc_errors() -> None:
    server = SilenceCutMCPServer(client=FakeSilenceCutClient())
    bad_method = server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
    assert bad_method is not None
    assert bad_method["error"]["code"] == -32601

    bad_tool = server.handle_message(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope", "arguments": {}}}
    )
    assert bad_tool is not None
    assert bad_tool["error"]["code"] == -32602


# ---------------------------------------------------------------------------
# Tool behavior tests
# ---------------------------------------------------------------------------


def test_health_and_timeline_and_playhead() -> None:
    client = FakeSilenceCutClient(
        {
            ("GET", "/api/health"): {"status": "ok", "bridge": {"connected": True}},
            ("GET", "/api/timeline/snapshot"): {
                "project_name": "Demo",
                "timeline_name": "Timeline 1",
                "timeline_fps": 24.0,
                "items": [],
            },
            ("GET", "/api/markings/playhead"): {
                "connected": True,
                "playhead_sec": 12.5,
                "timecode": "01:00:12:12",
            },
        }
    )
    server = SilenceCutMCPServer(client=client)

    is_err, health = _call_tool(server, "silencecut_health")
    assert not is_err
    assert health["bridge"]["connected"] is True

    is_err, tl = _call_tool(server, "silencecut_get_timeline")
    assert not is_err
    assert tl["timeline_name"] == "Timeline 1"

    is_err, ph = _call_tool(server, "silencecut_get_playhead")
    assert not is_err
    assert ph["playhead_sec"] == 12.5


def test_cut_silences_apply_and_dry_run() -> None:
    seg = {
        "index": 0,
        "clip_index": 0,
        "media_pool_item_id": "m1",
        "name": "clip.mp4",
        "file_path": "/tmp/clip.mp4",
        "start_sec": 0.0,
        "end_sec": 5.0,
        "start_frame": 0,
        "end_frame": 120,
        "clip_fps": 24.0,
    }
    client = FakeSilenceCutClient(
        {
            ("POST", "/api/silence/analyze"): {
                "job_id": "job1",
                "timeline_name": "Main",
                "duration_sec": 10.0,
                "kept_duration_sec": 5.0,
                "removed_silence_sec": 5.0,
                "fps": 24.0,
                "kept_segments": [seg],
                "mode_used": "vad_fast",
            },
            ("POST", "/api/silence/apply"): {
                "status": "ok",
                "timeline_name": "Main_SilenceCut",
                "appended_clips": 1,
            },
        }
    )
    server = SilenceCutMCPServer(client=client)

    # Dry run should NOT call /api/silence/apply
    is_err, dry = _call_tool(server, "silencecut_cut_silences", {"apply": False})
    assert not is_err
    assert dry["applied"] is False
    assert dry["kept_segment_count"] == 1
    assert len(client.calls) == 1

    # Full run should analyze + apply
    is_err, full = _call_tool(
        server,
        "silencecut_cut_silences",
        {"apply": True, "new_timeline_name": "Main_Clean"},
    )
    assert not is_err
    assert full["applied"] is True
    assert full["resolve_result"]["timeline_name"] == "Main_SilenceCut"
    assert client.calls[-1][1] == "/api/silence/apply"
    assert client.calls[-1][2]["new_timeline_name"] == "Main_Clean"


def test_add_captions_transcribe_and_apply() -> None:
    cues = [{"index": 0, "start_ms": 0, "end_ms": 900, "text": "HELLO WORLD", "words": []}]
    client = FakeSilenceCutClient(
        {
            ("POST", "/api/captions/transcribe"): {
                "job_id": "cap1",
                "timeline_name": "Main_SilenceCut",
                "model_key": "small",
                "language": "en",
                "duration_sec": 5.0,
                "fps": 24.0,
                "words": [{"text": "Hello", "start_ms": 0, "end_ms": 400}],
                "cues": cues,
            },
            ("POST", "/api/captions/apply"): {
                "status": "ok",
                "placed_cues": 1,
                "styled_cues": 1,
            },
        }
    )
    server = SilenceCutMCPServer(client=client)
    is_err, res = _call_tool(
        server,
        "silencecut_add_captions",
        {"model_key": "small", "low_power_mode": True, "track_index": 2},
    )
    assert not is_err
    assert res["applied"] is True
    assert res["cue_count"] == 1
    assert res["resolve_result"]["placed_cues"] == 1


def test_auto_sfx_end_to_end() -> None:
    cue = {
        "id": "c1",
        "timestamp_sec": 2.0,
        "category": "whoosh",
        "asset_id": "a1",
        "asset_name": "Whoosh 1",
        "cached_wav_path": "/tmp/w.wav",
        "reason": "cut",
        "sync_mode": "peak",
        "peak_offset_ms": 120,
        "duration_ms": 400,
        "track_index": 2,
        "record_frame": 86448,
    }
    client = FakeSilenceCutClient(
        {
            ("POST", "/api/sfx/resolve-context"): {
                "timeline_name": "Main_SilenceCut",
                "timeline_fps": 24.0,
                "timeline_start_frame": 86400,
                "cut_boundaries_sec": [2.0],
                "speech_intervals": [{"start_sec": 0.0, "end_sec": 2.0}],
                "file_paths": ["/tmp/vid.mp4"],
            },
            ("POST", "/api/sfx/visual-cues"): {
                "cues": [
                    {
                        "timestamp_sec": 2.0,
                        "score": 0.8,
                        "kind": "ui_popup",
                        "suggested_category": "pop",
                        "reason": "UI popup",
                    }
                ]
            },
            ("POST", "/api/sfx/plan"): {"cues": [cue]},
            ("POST", "/api/sfx/render"): {
                "rendered_count": 1,
                "dispatched": True,
                "bridge_result": {"placed_clips": 1},
            },
        }
    )
    server = SilenceCutMCPServer(client=client)
    is_err, res = _call_tool(server, "silencecut_auto_sfx", {"density": "energetic"})
    assert not is_err
    assert res["applied"] is True
    assert res["visual_cues_detected"] == 1
    assert res["rendered_count"] == 1


def test_place_broll_reads_manifest_file(tmp_path: Path) -> None:
    manifest_file = tmp_path / "broll.json"
    manifest_file.write_text('[{"id": "b1", "start_sec": 3.0, "title": "Intro"}]', encoding="utf-8")

    client = FakeSilenceCutClient(
        {
            ("POST", "/api/broll/scan-folder"): {
                "total_videos": 1,
                "videos": [{"file_path": "/tmp/b1.mp4", "filename": "b1.mp4"}],
            },
            ("POST", "/api/broll/parse-manifest"): {
                "clips": [{"id": "b1", "start_sec": 3.0, "title": "Intro"}]
            },
            ("POST", "/api/broll/match"): {
                "matched": [{"id": "b1", "start_sec": 3.0, "file_path": "/tmp/b1.mp4"}]
            },
            ("POST", "/api/broll/apply"): {
                "dispatched": True,
                "bridge_result": {"placed_clips": 1},
            },
        }
    )
    server = SilenceCutMCPServer(client=client)
    is_err, res = _call_tool(
        server,
        "silencecut_place_broll",
        {"folder_path": str(tmp_path), "manifest_path": str(manifest_file)},
    )
    assert not is_err
    assert res["dispatched"] is True
    assert res["matched_clips"] == 1


def test_add_marking_and_master_audio() -> None:
    client = FakeSilenceCutClient(
        {
            ("POST", "/api/markings/render"): {
                "mov_filename": "mark_1.mov",
                "cached": False,
                "duration_sec": 3.0,
                "dispatched": True,
                "bridge_result": {"placed_clips": 2},
            },
            ("POST", "/api/audio-master/scan"): {
                "project_name": "Demo",
                "timeline_name": "Main",
                "timeline_fps": 24.0,
                "timeline_duration_sec": 30.0,
                "tracks": [{"track_index": 1, "enabled": True, "role": "voiceover"}],
                "settings": {"preset": "youtube_punchy", "voiceover_target_lufs": -14.0},
            },
            ("POST", "/api/audio-master/render"): {
                "job_id": "am1",
                "timeline_name": "Main",
                "total_clips_leveled": 4,
                "stems": [{"role": "voiceover", "file_path": "/tmp/vo.wav"}],
                "final_mix": {"file_path": "/tmp/mix.wav", "measured_lufs": -14.1, "peak_dbfs": -1.0},
            },
            ("POST", "/api/audio-master/apply"): {
                "ok": True,
                "placed_tracks": [{"role": "voiceover", "track_index": 5}],
                "muted_source_tracks": [1],
            },
        }
    )
    server = SilenceCutMCPServer(client=client)

    is_err, m_res = _call_tool(
        server,
        "silencecut_add_marking",
        {"style": "underline_swoosh", "timestamps_sec": [4.0, 12.5]},
    )
    assert not is_err
    assert m_res["dispatched"] is True

    is_err, am_res = _call_tool(
        server,
        "silencecut_master_audio",
        {"voiceover_target_lufs": -14.0, "output_mode": "per_role_stems"},
    )
    assert not is_err
    assert am_res["applied"] is True
    assert am_res["final_mix_lufs"] == -14.1


def test_api_request_guardrail_and_error_handling() -> None:
    client = FakeSilenceCutClient(
        {
            ("GET", "/api/health"): SilenceCutAPIError("Backend offline", status_code=None),
        }
    )
    server = SilenceCutMCPServer(client=client)

    # Disallowed path outside /api/
    is_err, msg = _call_tool(server, "silencecut_api_request", {"method": "GET", "path": "/bridge/result"})
    assert is_err is True
    assert "/api/" in msg

    # Backend offline returns isError=True cleanly without raising
    is_err, msg = _call_tool(server, "silencecut_health")
    assert is_err is True
    assert "Backend offline" in msg


def test_serve_stdio_roundtrip_and_parse_error_recovery() -> None:
    client = FakeSilenceCutClient({("GET", "/api/health"): {"status": "ok"}})
    server = SilenceCutMCPServer(client=client)

    stdin = io.StringIO(
        "\n".join(
            [
                "{not-valid-json",
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "silencecut_health", "arguments": {}},
                    }
                ),
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    server.serve_stdio(stdin=stdin, stdout=stdout)

    lines = [json.loads(line) for line in stdout.getvalue().strip().splitlines()]
    assert len(lines) == 3
    assert lines[0]["error"]["code"] == -32700
    assert lines[1]["id"] == 1
    assert lines[1]["result"]["serverInfo"]["name"] == SERVER_NAME
    assert lines[2]["id"] == 2
    assert lines[2]["result"]["isError"] is False
    assert json.loads(lines[2]["result"]["content"][0]["text"])["status"] == "ok"
