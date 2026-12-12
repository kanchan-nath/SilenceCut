"""FastAPI routes for previewing and executing full DaVinci Resolve + SilenceCut project cleanup."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.bridge.manager import BridgeExecutionError, BridgeUnavailableError, bridge_manager
from app.core.project_cleanup import build_disk_cleanup_preview, execute_disk_cleanup

router = APIRouter(prefix="/api/cleanup", tags=["cleanup"])


class CleanProjectExecuteRequest(BaseModel):
    """Explicit approval payload for wiping Resolve project contents, cache, and SilenceCut media."""

    confirm: bool = False
    clean_resolve_project: bool = True
    clean_project_cache: bool = True
    clean_all_resolve_cache: bool = False
    clean_project_media: bool = True
    clean_shared_media: bool = False
    clean_temp_files: bool = True


@router.get("/preview")
async def preview_project_cleanup() -> dict[str, Any]:
    """Inspect active Resolve project items and disk cache sizes without deleting anything."""
    bridge_status = bridge_manager.status()
    resolve_connected = bool(bridge_status.get("connected"))
    resolve_info: dict[str, Any] = {
        "connected": resolve_connected,
        "project_name": str(bridge_status.get("project_name") or ""),
        "project_unique_id": "",
        "timeline_count": 0,
        "timeline_names": [],
        "media_pool_clip_count": 0,
        "media_pool_folder_count": 0,
        "render_job_count": 0,
        "cache_clip_path": "",
        "error": None,
    }

    if resolve_connected:
        try:
            inspected = await bridge_manager.execute_command(
                "inspect_project_cleanup",
                {},
                timeout_sec=30.0,
            )
            resolve_info.update(
                {
                    "connected": True,
                    "project_name": str(inspected.get("project_name") or resolve_info["project_name"]),
                    "project_unique_id": str(inspected.get("project_unique_id") or ""),
                    "timeline_count": int(inspected.get("timeline_count") or 0),
                    "timeline_names": list(inspected.get("timeline_names") or []),
                    "media_pool_clip_count": int(inspected.get("media_pool_clip_count") or 0),
                    "media_pool_folder_count": int(inspected.get("media_pool_folder_count") or 0),
                    "render_job_count": int(inspected.get("render_job_count") or 0),
                    "cache_clip_path": str(inspected.get("cache_clip_path") or ""),
                }
            )
        except (BridgeUnavailableError, BridgeExecutionError) as exc:
            resolve_info["error"] = str(exc)

    disk_preview = build_disk_cleanup_preview(
        project_name=resolve_info["project_name"] or None,
        project_unique_id=resolve_info["project_unique_id"] or None,
        reported_cache_path=resolve_info["cache_clip_path"] or None,
    )

    return {
        "resolve": resolve_info,
        "disk": disk_preview,
        "preserves": [
            "DaVinci Resolve Project Settings (resolution, FPS, color management, working folders)",
            "Original raw footage files on disk",
        ],
    }


@router.post("/execute")
async def execute_project_cleanup(req: CleanProjectExecuteRequest) -> dict[str, Any]:
    """Execute the approved cleanup across DaVinci Resolve and local cache/media directories."""
    if not req.confirm:
        raise HTTPException(
            status_code=400,
            detail="Explicit approval (confirm=true) is required before cleaning the project.",
        )

    if not any(
        [
            req.clean_resolve_project,
            req.clean_project_cache,
            req.clean_all_resolve_cache,
            req.clean_project_media,
            req.clean_shared_media,
            req.clean_temp_files,
        ]
    ):
        raise HTTPException(
            status_code=400,
            detail="Select at least one cleanup target before running Clean Project.",
        )

    bridge_status = bridge_manager.status()
    project_name = str(bridge_status.get("project_name") or "")
    project_unique_id = ""
    cache_clip_path = ""
    resolve_result: dict[str, Any] | None = None
    warnings: list[str] = []

    # 1. Clean inside DaVinci Resolve first so Resolve releases file/cache references cleanly
    if req.clean_resolve_project:
        if not bridge_manager.is_connected():
            raise HTTPException(
                status_code=503,
                detail=(
                    "DaVinci Resolve bridge is not connected. Run Workspace -> Scripts -> SilenceCut "
                    "inside Resolve, or uncheck 'Wipe DaVinci Resolve project' to clean disk files only."
                ),
            )
        try:
            resolve_result = await bridge_manager.execute_command(
                "clean_project",
                {},
                timeout_sec=60.0,
            )
            project_name = str(resolve_result.get("project_name") or project_name)
            project_unique_id = str(resolve_result.get("project_unique_id") or "")
            cache_clip_path = str(resolve_result.get("cache_clip_path") or "")
            bridge_manager.clear_timeline()
        except (BridgeUnavailableError, BridgeExecutionError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    elif bridge_manager.is_connected() and (req.clean_project_cache or req.clean_all_resolve_cache):
        # Fetch project UUID & cache path read-only so project-scoped cache cleanup is accurate
        try:
            inspected = await bridge_manager.execute_command(
                "inspect_project_cleanup",
                {},
                timeout_sec=20.0,
            )
            project_name = str(inspected.get("project_name") or project_name)
            project_unique_id = str(inspected.get("project_unique_id") or "")
            cache_clip_path = str(inspected.get("cache_clip_path") or "")
        except (BridgeUnavailableError, BridgeExecutionError) as exc:
            warnings.append(f"Could not inspect Resolve project metadata: {exc}")

    # 2. Clean approved disk directories (Resolve CacheClip, SilenceCut Media, /tmp/silencecut)
    disk_result = execute_disk_cleanup(
        project_name=project_name or None,
        project_unique_id=project_unique_id or None,
        reported_cache_path=cache_clip_path or None,
        clean_project_cache=req.clean_project_cache,
        clean_all_resolve_cache=req.clean_all_resolve_cache,
        clean_project_media=req.clean_project_media,
        clean_shared_media=req.clean_shared_media,
        clean_temp_files=req.clean_temp_files,
    )
    warnings.extend(disk_result.get("warnings") or [])

    return {
        "ok": True,
        "project_name": project_name,
        "project_settings_preserved": True,
        "raw_footage_untouched": True,
        "resolve": resolve_result,
        "disk": disk_result,
        "warnings": warnings,
    }
