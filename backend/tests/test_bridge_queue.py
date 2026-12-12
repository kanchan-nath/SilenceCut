"""Tests for the Resolve HTTP long-poll bridge queue and API endpoints."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.bridge.manager import bridge_manager
from app.main import app


@pytest.fixture(autouse=True)
def _reset_bridge() -> None:
    bridge_manager.reset_for_tests()
    yield
    bridge_manager.reset_for_tests()


def test_health_and_disconnected_snapshot() -> None:
    """Health succeeds offline while snapshot returns 503 until Resolve connects."""

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["bridge"]["connected"] is False

            snap = await client.get("/api/timeline/snapshot")
            assert snap.status_code == 503

    asyncio.run(_run())


def test_bridge_roundtrip_snapshot_and_apply() -> None:
    """Simulate Resolve Lua worker polling /bridge/next-command and posting /bridge/result."""

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            reg = await client.post(
                "/bridge/register",
                json={
                    "product": "DaVinci Resolve",
                    "version": "21.2.0",
                    "project_name": "Demo",
                    "timeline_name": "Timeline 1",
                    "timeline_fps": 24.0,
                },
            )
            assert reg.status_code == 200
            assert reg.json()["bridge"]["connected"] is True

            async def resolve_worker(expected_action: str, reply_data: dict) -> dict:
                cmd = (await client.get("/bridge/next-command?timeout=5")).json()
                assert cmd["action"] == expected_action
                res = await client.post(
                    "/bridge/result",
                    json={"command_id": cmd["command_id"], "ok": True, "data": reply_data},
                )
                assert res.status_code == 200
                return cmd

            snap_task = asyncio.create_task(client.get("/api/timeline/snapshot"))
            worker_task = asyncio.create_task(
                resolve_worker(
                    "get_timeline_snapshot",
                    {
                        "project_name": "Demo",
                        "timeline_name": "Timeline 1",
                        "timeline_fps": 24.0,
                        "audio_items": [],
                        "items": [
                            {
                                "clip_index": 0,
                                "media_pool_item_id": "id-1",
                                "name": "Clip1.mp4",
                                "file_path": "/tmp/Clip1.mp4",
                                "tl_start": 0.0,
                                "tl_end": 12.0,
                                "src_start_frame": 111,
                                "src_end_frame": 470,
                                "clip_fps": 29.97,
                            },
                            {
                                "clip_index": 1,
                                "media_pool_item_id": "id-2",
                                "name": "Clip2.mp4",
                                "file_path": "/tmp/Clip2.mp4",
                                "tl_start": 12.0,
                                "tl_end": 53.1,
                                "src_start_frame": 0,
                                "src_end_frame": 1230,
                                "clip_fps": 29.97,
                            },
                        ],
                    },
                )
            )
            snap_resp, _ = await asyncio.gather(snap_task, worker_task)
            assert snap_resp.status_code == 200
            assert len(snap_resp.json()["items"]) == 2

            apply_task = asyncio.create_task(
                client.post(
                    "/api/silence/apply",
                    json={
                        "new_timeline_name": "Timeline 1_SilenceCut",
                        "timeline_fps": 24.0,
                        "kept_segments": [
                            {
                                "index": 0,
                                "clip_index": 0,
                                "media_pool_item_id": "id-1",
                                "name": "Clip1.mp4",
                                "file_path": "/tmp/Clip1.mp4",
                                "start_sec": 0.0,
                                "end_sec": 4.0,
                                "start_frame": 111,
                                "end_frame": 231,
                                "clip_fps": 29.97,
                            }
                        ],
                    },
                )
            )
            apply_worker = asyncio.create_task(
                resolve_worker(
                    "create_cut_timeline",
                    {"timeline_name": "Timeline 1_SilenceCut", "appended_clips": 1},
                )
            )
            apply_resp, _ = await asyncio.gather(apply_task, apply_worker)
            assert apply_resp.status_code == 200
            assert apply_resp.json()["appended_clips"] == 1

    asyncio.run(_run())
