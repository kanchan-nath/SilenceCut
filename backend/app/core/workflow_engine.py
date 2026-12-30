"""Global Custom Workflows Engine: permanent disk storage, 20-feature registry, sequential runner, retry, undo/redo/remove."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app.core.workflow_schemas import (
    CustomWorkflow,
    StepRangeMode,
    WorkflowCreateRequest,
    WorkflowFeatureCatalogItem,
    WorkflowHistoryActionResponse,
    WorkflowRangeMode,
    WorkflowRunRequest,
    WorkflowRunResponse,
    WorkflowStepConfig,
    WorkflowStepRunResult,
    WorkflowStepUpsertRequest,
    WorkflowUpdateRequest,
)

# Dynamic registry of all 20 SilenceCut features.
# Adding a new future feature (#21+) here automatically exposes it in the Workflow Builder.
WORKFLOW_FEATURE_REGISTRY: list[WorkflowFeatureCatalogItem] = [
    WorkflowFeatureCatalogItem(
        feature_id="silence",
        step=1,
        short_title="Silence Cut",
        title="Silence Removal",
        phase="Structure",
        description="Analyze & cut dead air / pauses across timeline or Mark In/Out.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="speed",
        step=2,
        short_title="Speed",
        title="Speed & Pacing",
        phase="Structure",
        description="Apply native OTIO 1.0x–2.0x playback speed across timeline or Mark In/Out.",
        execution_mode="auto",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="facecam",
        step=3,
        short_title="Facecam Pro",
        title="Facecam Pro",
        phase="Visual Base",
        description="Color-grade and sharpen A-roll facecam clips.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="dynamic_zoom",
        step=4,
        short_title="Dynamic Zoom",
        title="Dynamic Zoom",
        phase="Visual Base",
        description="Apply smooth native Fusion zoom curves (Hold & Zoom, Subtle Breathe, Punch).",
        execution_mode="auto",
        supports_remove=True,
        supports_mark_in_out=True,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="frame_mask",
        step=5,
        short_title="Frame & Mask",
        title="Frame & Mask Studio",
        phase="Visual Base",
        description="Shape facecams or macOS screens with rounded corners, borders, shadow & pop-in/out.",
        execution_mode="auto",
        supports_remove=True,
        supports_mark_in_out=True,
        default_track_index=2,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="voice",
        step=6,
        short_title="Voice Clean",
        title="Voice Enhancer",
        phase="Audio Base",
        description="Denoise, EQ, and loudness-level dialogue tracks.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="audio_fx",
        step=7,
        short_title="Audio FX",
        title="Audio FX",
        phase="Audio Base",
        description="Apply creative vocal effects (telephone, vintage radio, echo, pitch).",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="captions",
        step=8,
        short_title="Captions",
        title="Pop-Up Captions (OGraf)",
        phase="Visuals & Pacing",
        description="Word-synced OGraf captions or selective SRT pops.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=2,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="broll",
        step=9,
        short_title="Auto B-Roll",
        title="Auto B-Roll",
        phase="Visuals & Pacing",
        description="Place B-Roll clips onto upper video tracks using SRT/JSON manifest.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=4,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="markings",
        step=10,
        short_title="Markings",
        title="Hand Markings",
        phase="Visuals & Pacing",
        description="Draw animated circles, highlights, and swooshes with synced SFX.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=4,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="transitions",
        step=11,
        short_title="Transitions",
        title="Transitions",
        phase="Visuals & Pacing",
        description="Apply native transitions or ProRes 4444 alpha overlays at cut points.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="sfx",
        step=12,
        short_title="Auto-SFX",
        title="Auto-SFX",
        phase="Final Mix",
        description="Scan cuts and place frame-accurate whooshes, pops, hits, and risers.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=3,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="bgm",
        step=13,
        short_title="Auto-BGM",
        title="Auto-BGM",
        phase="Final Mix",
        description="Arrange beat-synced background music to the timeline length.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=4,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="audio_master",
        step=14,
        short_title="Audio Master",
        title="Final Audio Master",
        phase="Final Mix",
        description="Level all A2+ tracks relative to A1 Voiceover with smooth VO-following ducking.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="kinetic",
        step=15,
        short_title="Kinetic",
        title="Kinetic Motion Graphics",
        phase="Motion B-Roll",
        description="Generate fast word-onset kinetic typography clips on Track V2.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=2,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="motion_graphics",
        step=16,
        short_title="Motion GFX",
        title="Normal Motion Graphics",
        phase="Motion B-Roll",
        description="Render animated HUD callouts, progress bars, and 3D solids.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=2,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="eclipse",
        step=17,
        short_title="Eclipse",
        title="Eclipse Videographics",
        phase="Motion B-Roll",
        description="Create Swiss/Japanese alternating light/dark poster motion graphics.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=2,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="image_anim",
        step=18,
        short_title="Image Anim",
        title="Image Animation + SFX",
        phase="Overlays",
        description="Animate overlay images with YouTuber pops, drops, whips, and synced SFX.",
        execution_mode="auto",
        supports_remove=True,
        supports_mark_in_out=True,
        default_track_index=2,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="auto_images",
        step=19,
        short_title="Auto Images",
        title="Auto Images + Green Screen",
        phase="Overlays",
        description="Batch-place JSON-timed overlay images with transparent PNG or DeltaKeyer.",
        execution_mode="interactive",
        supports_remove=False,
        supports_mark_in_out=True,
        default_track_index=3,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="screen_focus",
        step=20,
        short_title="Screen Focus",
        title="Screen Zoom & Pan Focus",
        phase="Overlays",
        description="Zoom into macOS screenshots/clips and pan across waypoints with Spotlight & SFX.",
        execution_mode="interactive",
        supports_remove=True,
        supports_mark_in_out=True,
        default_track_index=2,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="wallpaper_bg",
        step=21,
        short_title="Wallpaper V1",
        title="Background Wallpaper (V1)",
        phase="Visual Base",
        description="Auto-shift video tracks +1, loop wallpaper video-only on V1 to timeline end, and lock V1.",
        execution_mode="auto",
        supports_remove=True,
        supports_mark_in_out=False,
        default_track_index=1,
    ),
    WorkflowFeatureCatalogItem(
        feature_id="compound_split",
        step=22,
        short_title="Split & Compound",
        title="Track Split & Compound (V2 → V3)",
        phase="Structure",
        description="Duplicate V2 clips video-only to V3 and wrap each track into named native Compound or Fusion Clips (macOS_screen + facecam).",
        execution_mode="auto",
        supports_remove=True,
        supports_mark_in_out=False,
        default_track_index=2,
    ),
]

FEATURE_BY_ID: dict[str, WorkflowFeatureCatalogItem] = {
    item.feature_id: item for item in WORKFLOW_FEATURE_REGISTRY
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_workflows_store_path(store_path: Path | None = None) -> Path:
    if store_path is not None:
        return store_path
    env_path = os.environ.get("SILENCECUT_WORKFLOWS_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return Path.home() / ".silencecut" / "workflows.json"


def get_workflow_history_path(history_path: Path | None = None) -> Path:
    if history_path is not None:
        return history_path
    env_path = os.environ.get("SILENCECUT_WORKFLOW_HISTORY_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return Path.home() / ".silencecut" / "workflow_history.json"


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _load_history(history_path: Path | None = None) -> dict[str, dict[str, list[dict[str, Any]]]]:
    path = get_workflow_history_path(history_path)
    raw = _read_json(path, {})
    return raw if isinstance(raw, dict) else {}


def _save_history(
    data: dict[str, dict[str, list[dict[str, Any]]]],
    history_path: Path | None = None,
) -> None:
    path = get_workflow_history_path(history_path)
    _atomic_write_json(path, data)


def _attach_history_flags(
    wf: CustomWorkflow,
    history: dict[str, dict[str, list[dict[str, Any]]]],
) -> CustomWorkflow:
    entry = history.get(wf.id) or {}
    wf.can_undo = len(entry.get("undo", [])) > 0
    wf.can_redo = len(entry.get("redo", [])) > 0
    return wf


def list_workflows(
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> list[CustomWorkflow]:
    path = get_workflows_store_path(store_path)
    raw = _read_json(path, {"workflows": []})
    items = raw.get("workflows", []) if isinstance(raw, dict) else []
    history = _load_history(history_path)
    out: list[CustomWorkflow] = []
    for it in items:
        try:
            wf = CustomWorkflow.model_validate(it)
            out.append(_attach_history_flags(wf, history))
        except Exception:
            continue
    return out


def _save_workflows_list(
    workflows: list[CustomWorkflow],
    store_path: Path | None = None,
) -> None:
    path = get_workflows_store_path(store_path)
    payload = {
        "version": 1,
        "updated_at": _now_iso(),
        "workflows": [w.model_dump(exclude={"can_undo", "can_redo"}) for w in workflows],
    }
    _atomic_write_json(path, payload)


def get_workflow(
    workflow_id: str,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> CustomWorkflow:
    for wf in list_workflows(store_path=store_path, history_path=history_path):
        if wf.id == workflow_id:
            return wf
    raise KeyError(f"Workflow not found: {workflow_id}")


def create_workflow(
    req: WorkflowCreateRequest,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> CustomWorkflow:
    workflows = list_workflows(store_path=store_path, history_path=history_path)
    now = _now_iso()
    wf = CustomWorkflow(
        id=f"wf_{uuid.uuid4().hex[:10]}",
        name=req.name.strip(),
        description=req.description.strip(),
        range_mode=req.range_mode,
        steps=[],
        created_at=now,
        updated_at=now,
    )
    workflows.append(wf)
    _save_workflows_list(workflows, store_path=store_path)
    return wf


def update_workflow(
    workflow_id: str,
    req: WorkflowUpdateRequest,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> CustomWorkflow:
    workflows = list_workflows(store_path=store_path, history_path=history_path)
    for idx, wf in enumerate(workflows):
        if wf.id == workflow_id:
            if req.name is not None:
                wf.name = req.name.strip()
            if req.description is not None:
                wf.description = req.description.strip()
            if req.range_mode is not None:
                wf.range_mode = req.range_mode
            wf.updated_at = _now_iso()
            workflows[idx] = wf
            _save_workflows_list(workflows, store_path=store_path)
            return wf
    raise KeyError(f"Workflow not found: {workflow_id}")


def duplicate_workflow(
    workflow_id: str,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> CustomWorkflow:
    workflows = list_workflows(store_path=store_path, history_path=history_path)
    src = next((w for w in workflows if w.id == workflow_id), None)
    if src is None:
        raise KeyError(f"Workflow not found: {workflow_id}")
    now = _now_iso()
    cloned_steps = [
        s.model_copy(update={"id": f"st_{uuid.uuid4().hex[:10]}", "updated_at": now})
        for s in src.steps
    ]
    copy_wf = CustomWorkflow(
        id=f"wf_{uuid.uuid4().hex[:10]}",
        name=f"{src.name} (Copy)",
        description=src.description,
        range_mode=src.range_mode,
        steps=cloned_steps,
        created_at=now,
        updated_at=now,
    )
    workflows.append(copy_wf)
    _save_workflows_list(workflows, store_path=store_path)
    return copy_wf


def delete_workflow(
    workflow_id: str,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> bool:
    workflows = list_workflows(store_path=store_path, history_path=history_path)
    kept = [w for w in workflows if w.id != workflow_id]
    if len(kept) == len(workflows):
        return False
    _save_workflows_list(kept, store_path=store_path)
    history = _load_history(history_path)
    if workflow_id in history:
        del history[workflow_id]
        _save_history(history, history_path=history_path)
    return True


def upsert_workflow_step(
    workflow_id: str,
    req: WorkflowStepUpsertRequest,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> CustomWorkflow:
    workflows = list_workflows(store_path=store_path, history_path=history_path)
    now = _now_iso()
    cat = FEATURE_BY_ID.get(req.feature_id)
    resolved_label = (req.label or "").strip() or (cat.title if cat else req.feature_id)
    resolved_track = req.track_index
    if resolved_track is None and isinstance(req.params.get("track_index"), int):
        resolved_track = int(req.params["track_index"])
    elif resolved_track is None and cat is not None:
        resolved_track = cat.default_track_index

    for idx, wf in enumerate(workflows):
        if wf.id != workflow_id:
            continue
        if req.step_id:
            for s_idx, existing in enumerate(wf.steps):
                if existing.id == req.step_id:
                    wf.steps[s_idx] = WorkflowStepConfig(
                        id=existing.id,
                        feature_id=req.feature_id,
                        label=resolved_label,
                        enabled=req.enabled,
                        range_mode=req.range_mode,
                        track_index=resolved_track,
                        summary=req.summary,
                        params=dict(req.params),
                        updated_at=now,
                    )
                    wf.updated_at = now
                    workflows[idx] = wf
                    _save_workflows_list(workflows, store_path=store_path)
                    return wf

        new_step = WorkflowStepConfig(
            id=req.step_id or f"st_{uuid.uuid4().hex[:10]}",
            feature_id=req.feature_id,
            label=resolved_label,
            enabled=req.enabled,
            range_mode=req.range_mode,
            track_index=resolved_track,
            summary=req.summary,
            params=dict(req.params),
            updated_at=now,
        )
        wf.steps.append(new_step)
        wf.updated_at = now
        workflows[idx] = wf
        _save_workflows_list(workflows, store_path=store_path)
        return wf

    raise KeyError(f"Workflow not found: {workflow_id}")


def remove_workflow_step_from_def(
    workflow_id: str,
    step_id: str,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> CustomWorkflow:
    workflows = list_workflows(store_path=store_path, history_path=history_path)
    for idx, wf in enumerate(workflows):
        if wf.id != workflow_id:
            continue
        wf.steps = [s for s in wf.steps if s.id != step_id]
        wf.updated_at = _now_iso()
        workflows[idx] = wf
        _save_workflows_list(workflows, store_path=store_path)
        return wf
    raise KeyError(f"Workflow not found: {workflow_id}")


def reorder_workflow_steps(
    workflow_id: str,
    step_ids: list[str],
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> CustomWorkflow:
    workflows = list_workflows(store_path=store_path, history_path=history_path)
    for idx, wf in enumerate(workflows):
        if wf.id != workflow_id:
            continue
        by_id = {s.id: s for s in wf.steps}
        ordered: list[WorkflowStepConfig] = []
        seen: set[str] = set()
        for sid in step_ids:
            if sid in by_id and sid not in seen:
                ordered.append(by_id[sid])
                seen.add(sid)
        for s in wf.steps:
            if s.id not in seen:
                ordered.append(s)
        wf.steps = ordered
        wf.updated_at = _now_iso()
        workflows[idx] = wf
        _save_workflows_list(workflows, store_path=store_path)
        return wf
    raise KeyError(f"Workflow not found: {workflow_id}")


def _resolve_effective_range(
    workflow_range_mode: WorkflowRangeMode,
    step_range_mode: StepRangeMode,
    override: WorkflowRangeMode | None,
) -> StepRangeMode:
    active = override or workflow_range_mode
    if active == "step_default":
        return step_range_mode
    return active


def _extract_error_message(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        return str(exc.detail)
    return str(exc) or exc.__class__.__name__


async def _execute_single_step(
    step: WorkflowStepConfig,
    *,
    effective_range: StepRangeMode,
    track_override: int | None,
    mark_in_sec: float | None,
    mark_out_sec: float | None,
    timeline_fps: float,
    timeline_width: int,
    timeline_height: int,
) -> tuple[str, str, bool, dict[str, Any]]:
    """Invoke the real feature backend handler in-process so workflows stay 100% synced with feature updates."""
    use_mark = effective_range == "marked_range"
    cfg = dict(step.params or {})
    track_idx = (
        track_override
        if track_override is not None
        else (
            step.track_index
            if step.track_index is not None
            else int(cfg.get("track_index") or 1)
        )
    )

    if step.feature_id == "frame_mask":
        from app.api.frame_mask_routes import apply_frame_mask
        from app.core.frame_mask_schemas import FrameMaskApplyRequest, FrameMaskParams

        inner_params = FrameMaskParams.model_validate(cfg.get("params") or {})
        req = FrameMaskApplyRequest(
            track_index=track_idx,
            scope="marked_range" if use_mark else "entire_track",
            clip_indices=list(cfg.get("clip_indices") or []),
            use_mark_in_out=use_mark,
            mark_in_sec=mark_in_sec if use_mark else None,
            mark_out_sec=mark_out_sec if use_mark else None,
            timeline_fps=float(cfg.get("timeline_fps") or timeline_fps),
            timeline_width=int(cfg.get("timeline_width") or timeline_width),
            timeline_height=int(cfg.get("timeline_height") or timeline_height),
            params=inner_params,
        )
        res = await apply_frame_mask(req)
        return "completed", res.message, True, {"track_index": track_idx, "applied_clips": res.applied_clips}

    if step.feature_id == "dynamic_zoom":
        from app.api.dynamic_zoom_routes import apply_dynamic_zoom
        from app.core.dynamic_zoom_schemas import DynamicZoomApplyRequest, DynamicZoomParams

        inner_params = DynamicZoomParams.model_validate(cfg.get("params") or {})
        req = DynamicZoomApplyRequest(
            track_index=track_idx,
            scope="marked_range" if use_mark else "entire_track",
            clip_indices=list(cfg.get("clip_indices") or []),
            use_mark_in_out=use_mark,
            mark_in_sec=mark_in_sec if use_mark else None,
            mark_out_sec=mark_out_sec if use_mark else None,
            timeline_fps=float(cfg.get("timeline_fps") or timeline_fps),
            params=inner_params,
        )
        res = await apply_dynamic_zoom(req)
        return "completed", res.message, True, {"track_index": track_idx, "applied_clips": res.applied_clips}

    if step.feature_id == "image_anim":
        from app.api.image_anim_routes import apply_image_anim_batch
        from app.core.image_anim_schemas import ImageAnimBatchApplyRequest

        inner = dict(cfg.get("params") or {})
        preset_ids = list(cfg.get("preset_ids") or [])
        if not preset_ids:
            preset_ids = [str(inner.get("preset_id") or "pop_up")]
        req = ImageAnimBatchApplyRequest(
            track_index=track_idx,
            preset_ids=preset_ids,  # type: ignore[arg-type]
            direction=str(inner.get("direction") or "bottom"),  # type: ignore[arg-type]
            motion_blur=bool(inner.get("motion_blur", False)),
            exit_animation=str(inner.get("exit_animation") or "none"),  # type: ignore[arg-type]
            exit_duration_sec=float(inner.get("exit_duration_sec") or 0.22),
            sfx_enabled=bool(inner.get("sfx_enabled", True)),
            sfx_gain_offset_db=float(inner.get("sfx_gain_offset_db") or 0.0),
            audio_track_index=int(inner.get("audio_track_index") or 3),
            use_mark_in_out=use_mark,
            mark_in_sec=mark_in_sec if use_mark else None,
            mark_out_sec=mark_out_sec if use_mark else None,
        )
        res = await apply_image_anim_batch(req)
        return "completed", res.message, True, {"track_index": track_idx, "applied_clips": res.applied_count}

    if step.feature_id == "speed":
        from app.api.speed_routes import apply_speed_change
        from app.core.speed_schemas import SpeedApplyRequest

        req = SpeedApplyRequest(
            speed_factor=float(cfg.get("speed_factor") or 1.25),
            scope="marked_range" if use_mark else str(cfg.get("scope") or "entire_timeline"),  # type: ignore[arg-type]
            video_track_index=int(cfg.get("video_track_index") or track_idx or 1),
            audio_track_index=int(cfg.get("audio_track_index") or 1),
            new_timeline_name=cfg.get("new_timeline_name"),
            use_mark_in_out=use_mark,
            mark_in_sec=mark_in_sec if use_mark else None,
            mark_out_sec=mark_out_sec if use_mark else None,
        )
        res = await apply_speed_change(req)
        return "completed", res.message, False, {"timeline_name": res.new_timeline_name}

    if step.feature_id == "wallpaper_bg":
        from app.api.wallpaper_routes import apply_wallpaper_bg
        from app.core.wallpaper_schemas import WallpaperApplyRequest

        req = WallpaperApplyRequest(
            clip_name=str(cfg.get("clip_name") or ""),
            clip_media_id=str(cfg.get("clip_media_id") or ""),
            smart_shift=bool(cfg.get("smart_shift", True)),
            lock_v1=bool(cfg.get("lock_v1", True)),
            save_as_default=False,
        )
        res = await apply_wallpaper_bg(req)
        return (
            "completed",
            res.message,
            True,
            {
                "clip_name": res.clip_name,
                "tiles_placed": res.tiles_placed,
                "shifted_tracks": res.shifted_tracks,
                "v1_locked": res.v1_locked,
            },
        )

    if step.feature_id == "compound_split":
        from app.api.compound_split_routes import apply_compound_split
        from app.core.compound_split_schemas import CompoundSplitApplyRequest

        req = CompoundSplitApplyRequest(
            source_track=int(cfg.get("source_track") or track_idx or 2),
            target_track=int(cfg.get("target_track") or 3),
            source_name=str(cfg.get("source_name") or "macOS_screen"),
            target_name=str(cfg.get("target_name") or "facecam"),
            clip_type=str(cfg.get("clip_type") or "compound"),  # type: ignore[arg-type]
            duplicate_to_target=bool(cfg.get("duplicate_to_target", True)),
            wrap_source=bool(cfg.get("wrap_source", True)),
            wrap_target=bool(cfg.get("wrap_target", True)),
            append_timeline_prefix=bool(cfg.get("append_timeline_prefix", False)),
            skip_if_already_compound=bool(cfg.get("skip_if_already_compound", True)),
            dual_stream_split_mode=str(cfg.get("dual_stream_split_mode") or "auto"),  # type: ignore[arg-type]
            save_as_default=False,
        )
        res = await apply_compound_split(req)
        return (
            "completed",
            res.message,
            True,
            {
                "duplicated_clips": res.duplicated_clips,
                "source_compound_name": res.source_compound_name,
                "target_compound_name": res.target_compound_name,
                "clip_type": res.clip_type,
            },
        )

    # Interactive / asset-driven features pause cleanly with their saved config pre-loaded
    return (
        "paused_interactive",
        f"Paused at {step.label} — review your saved settings in the feature panel, click Apply, then resume the workflow.",
        bool(FEATURE_BY_ID.get(step.feature_id) and FEATURE_BY_ID[step.feature_id].supports_remove),
        {"feature_id": step.feature_id, "track_index": track_idx, "params": cfg},
    )


async def _remove_single_step(
    step: WorkflowStepConfig,
    *,
    effective_range: StepRangeMode,
    track_override: int | None,
    mark_in_sec: float | None,
    mark_out_sec: float | None,
) -> tuple[str, str, dict[str, Any]]:
    """Reverse/remove a step's timeline effect natively."""
    use_mark = effective_range == "marked_range"
    cfg = dict(step.params or {})
    track_idx = (
        track_override
        if track_override is not None
        else (
            step.track_index
            if step.track_index is not None
            else int(cfg.get("track_index") or 1)
        )
    )

    if step.feature_id == "frame_mask":
        from app.api.frame_mask_routes import remove_frame_mask
        from app.core.frame_mask_schemas import FrameMaskRemoveRequest

        res = await remove_frame_mask(
            FrameMaskRemoveRequest(
                track_index=track_idx,
                scope="marked_range" if use_mark else "entire_track",
                clip_indices=list(cfg.get("clip_indices") or []),
                use_mark_in_out=use_mark,
                mark_in_sec=mark_in_sec if use_mark else None,
                mark_out_sec=mark_out_sec if use_mark else None,
            )
        )
        return "completed", res.message, {"track_index": track_idx, "removed_clips": res.removed_clips}

    if step.feature_id == "dynamic_zoom":
        from app.api.dynamic_zoom_routes import remove_dynamic_zoom
        from app.core.dynamic_zoom_schemas import DynamicZoomRemoveRequest

        res = await remove_dynamic_zoom(
            DynamicZoomRemoveRequest(
                track_index=track_idx,
                scope="marked_range" if use_mark else "entire_track",
                clip_indices=list(cfg.get("clip_indices") or []),
                use_mark_in_out=use_mark,
                mark_in_sec=mark_in_sec if use_mark else None,
                mark_out_sec=mark_out_sec if use_mark else None,
            )
        )
        return "completed", res.message, {"track_index": track_idx, "removed_clips": res.removed_clips}

    if step.feature_id == "image_anim":
        from app.api.image_anim_routes import remove_image_anim_batch
        from app.core.image_anim_schemas import ImageAnimBatchRemoveRequest

        inner = dict(cfg.get("params") or {})
        res = await remove_image_anim_batch(
            ImageAnimBatchRemoveRequest(
                track_index=track_idx,
                audio_track_index=int(inner.get("audio_track_index") or 3),
                use_mark_in_out=use_mark,
                mark_in_sec=mark_in_sec if use_mark else None,
                mark_out_sec=mark_out_sec if use_mark else None,
            )
        )
        return "completed", res.message, {"track_index": track_idx, "removed_clips": res.removed_clips}

    if step.feature_id == "screen_focus":
        from app.api.screen_focus_routes import remove_screen_focus
        from app.core.screen_focus_schemas import ScreenFocusRemoveRequest

        res = await remove_screen_focus(
            ScreenFocusRemoveRequest(
                track_index=track_idx,
                scope="marked_range" if use_mark else "entire_track",
                clip_indices=list(cfg.get("clip_indices") or []),
                use_mark_in_out=use_mark,
                mark_in_sec=mark_in_sec if use_mark else None,
                mark_out_sec=mark_out_sec if use_mark else None,
            )
        )
        return "completed", res.message, {"track_index": track_idx, "removed_clips": res.removed_clips}

    if step.feature_id == "wallpaper_bg":
        from app.api.wallpaper_routes import remove_wallpaper_bg
        from app.core.wallpaper_schemas import WallpaperRemoveRequest

        res = await remove_wallpaper_bg(
            WallpaperRemoveRequest(
                unshift_tracks=bool(cfg.get("smart_shift", True)),
                unlock_v1=True,
                clip_name=str(cfg.get("clip_name") or ""),
            )
        )
        return "completed", res.message, {"removed_clips": res.removed_clips, "unshifted_tracks": res.unshifted_tracks}

    if step.feature_id == "compound_split":
        from app.api.compound_split_routes import remove_compound_split
        from app.core.compound_split_schemas import CompoundSplitRemoveRequest

        res = await remove_compound_split(
            CompoundSplitRemoveRequest(
                target_track=int(cfg.get("target_track") or 3),
                target_name=str(cfg.get("target_name") or ""),
            )
        )
        return "completed", res.message, {"removed_clips": res.removed_clips, "target_track": res.target_track}

    return "skipped", f"{step.label} does not support automated removal (use Resolve Undo).", {}


async def run_workflow(
    req: WorkflowRunRequest,
    *,
    store_path: Path | None = None,
    history_path: Path | None = None,
    record_history: bool = True,
) -> WorkflowRunResponse:
    if not req.workflow_id:
        raise ValueError("workflow_id is required")
    wf = get_workflow(req.workflow_id, store_path=store_path, history_path=history_path)
    if not wf.steps:
        raise ValueError(f'Workflow "{wf.name}" has no steps yet. Add at least one feature step.')

    run_id = f"run_{uuid.uuid4().hex[:10]}"
    results: list[WorkflowStepRunResult] = []
    executed_records: list[dict[str, Any]] = []
    failed_idx: int | None = None
    paused_idx: int | None = None

    for idx, step in enumerate(wf.steps):
        if idx < req.start_from_step_index:
            results.append(
                WorkflowStepRunResult(
                    step_id=step.id,
                    step_index=idx,
                    feature_id=step.feature_id,
                    label=step.label,
                    status="skipped",
                    message="Skipped (resuming from later step).",
                )
            )
            continue
        if not step.enabled:
            results.append(
                WorkflowStepRunResult(
                    step_id=step.id,
                    step_index=idx,
                    feature_id=step.feature_id,
                    label=step.label,
                    status="skipped",
                    message="Step disabled.",
                )
            )
            continue

        effective_range = _resolve_effective_range(
            wf.range_mode, step.range_mode, req.range_mode_override
        )
        track_override = req.step_track_overrides.get(step.id)

        try:
            status, msg, removable, detail = await _execute_single_step(
                step,
                effective_range=effective_range,
                track_override=track_override,
                mark_in_sec=req.mark_in_sec,
                mark_out_sec=req.mark_out_sec,
                timeline_fps=req.timeline_fps,
                timeline_width=req.timeline_width,
                timeline_height=req.timeline_height,
            )
        except Exception as exc:
            failed_idx = idx
            results.append(
                WorkflowStepRunResult(
                    step_id=step.id,
                    step_index=idx,
                    feature_id=step.feature_id,
                    label=step.label,
                    status="failed",
                    message=_extract_error_message(exc),
                    removable=False,
                )
            )
            break

        results.append(
            WorkflowStepRunResult(
                step_id=step.id,
                step_index=idx,
                feature_id=step.feature_id,
                label=step.label,
                status=status,  # type: ignore[arg-type]
                message=msg,
                removable=removable,
                detail=detail,
            )
        )
        if status == "completed":
            executed_records.append(
                {
                    "step": step.model_dump(),
                    "effective_range": effective_range,
                    "track_override": track_override,
                    "mark_in_sec": req.mark_in_sec,
                    "mark_out_sec": req.mark_out_sec,
                    "timeline_fps": req.timeline_fps,
                    "timeline_width": req.timeline_width,
                    "timeline_height": req.timeline_height,
                }
            )
        elif status == "paused_interactive":
            paused_idx = idx
            break

    history = _load_history(history_path)
    entry = history.setdefault(wf.id, {"undo": [], "redo": []})
    if record_history and executed_records:
        entry["undo"].append(
            {
                "run_id": run_id,
                "timestamp": _now_iso(),
                "request": req.model_dump(),
                "executed_steps": executed_records,
            }
        )
        entry["undo"] = entry["undo"][-20:]
        entry["redo"] = []
        _save_history(history, history_path=history_path)

    can_undo = len(entry.get("undo", [])) > 0
    can_redo = len(entry.get("redo", [])) > 0

    if failed_idx is not None:
        return WorkflowRunResponse(
            run_id=run_id,
            workflow_id=wf.id,
            workflow_name=wf.name,
            status="failed",
            failed_step_index=failed_idx,
            steps=results,
            can_undo=can_undo,
            can_redo=can_redo,
            message=f'Workflow "{wf.name}" stopped at Step {failed_idx + 1} ({wf.steps[failed_idx].label}).',
        )
    if paused_idx is not None:
        return WorkflowRunResponse(
            run_id=run_id,
            workflow_id=wf.id,
            workflow_name=wf.name,
            status="paused",
            paused_step_index=paused_idx,
            steps=results,
            can_undo=can_undo,
            can_redo=can_redo,
            message=f'Workflow "{wf.name}" paused at interactive Step {paused_idx + 1} ({wf.steps[paused_idx].label}).',
        )

    completed_count = sum(1 for r in results if r.status == "completed")
    return WorkflowRunResponse(
        run_id=run_id,
        workflow_id=wf.id,
        workflow_name=wf.name,
        status="completed",
        steps=results,
        can_undo=can_undo,
        can_redo=can_redo,
        message=f'Workflow "{wf.name}" completed ({completed_count} step(s) applied).',
    )


async def undo_workflow_run(
    workflow_id: str,
    *,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> WorkflowHistoryActionResponse:
    _ = get_workflow(workflow_id, store_path=store_path, history_path=history_path)
    history = _load_history(history_path)
    entry = history.setdefault(workflow_id, {"undo": [], "redo": []})
    if not entry["undo"]:
        return WorkflowHistoryActionResponse(
            action="undo",
            workflow_id=workflow_id,
            steps_processed=0,
            can_undo=False,
            can_redo=len(entry["redo"]) > 0,
            message="Nothing to undo for this workflow.",
        )

    last_run = entry["undo"].pop()
    executed_steps = list(last_run.get("executed_steps") or [])
    results: list[WorkflowStepRunResult] = []
    processed = 0

    # Strict reverse order so later effects (e.g. Dynamic Zoom) unwind before earlier ones (Frame & Mask)
    for rev_i, rec in enumerate(reversed(executed_steps)):
        step = WorkflowStepConfig.model_validate(rec["step"])
        eff_range: StepRangeMode = rec.get("effective_range", "marked_range")
        track_ov = rec.get("track_override")
        try:
            status, msg, detail = await _remove_single_step(
                step,
                effective_range=eff_range,
                track_override=track_ov,
                mark_in_sec=rec.get("mark_in_sec"),
                mark_out_sec=rec.get("mark_out_sec"),
            )
            if status == "completed":
                processed += 1
        except Exception as exc:
            status, msg, detail = "failed", _extract_error_message(exc), {}
        results.append(
            WorkflowStepRunResult(
                step_id=step.id,
                step_index=len(executed_steps) - 1 - rev_i,
                feature_id=step.feature_id,
                label=step.label,
                status=status,  # type: ignore[arg-type]
                message=msg,
                removable=True,
                detail=detail,
            )
        )

    entry["redo"].append(last_run)
    entry["redo"] = entry["redo"][-20:]
    _save_history(history, history_path=history_path)

    return WorkflowHistoryActionResponse(
        action="undo",
        workflow_id=workflow_id,
        steps_processed=processed,
        results=results,
        can_undo=len(entry["undo"]) > 0,
        can_redo=len(entry["redo"]) > 0,
        message=f"Undid last workflow run ({processed} step(s) removed in reverse order).",
    )


async def redo_workflow_run(
    workflow_id: str,
    *,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> WorkflowHistoryActionResponse:
    _ = get_workflow(workflow_id, store_path=store_path, history_path=history_path)
    history = _load_history(history_path)
    entry = history.setdefault(workflow_id, {"undo": [], "redo": []})
    if not entry["redo"]:
        return WorkflowHistoryActionResponse(
            action="redo",
            workflow_id=workflow_id,
            steps_processed=0,
            can_undo=len(entry["undo"]) > 0,
            can_redo=False,
            message="Nothing to redo for this workflow.",
        )

    to_redo = entry["redo"].pop()
    executed_steps = list(to_redo.get("executed_steps") or [])
    results: list[WorkflowStepRunResult] = []
    processed = 0

    for idx, rec in enumerate(executed_steps):
        step = WorkflowStepConfig.model_validate(rec["step"])
        eff_range: StepRangeMode = rec.get("effective_range", "marked_range")
        try:
            status, msg, removable, detail = await _execute_single_step(
                step,
                effective_range=eff_range,
                track_override=rec.get("track_override"),
                mark_in_sec=rec.get("mark_in_sec"),
                mark_out_sec=rec.get("mark_out_sec"),
                timeline_fps=float(rec.get("timeline_fps") or 24.0),
                timeline_width=int(rec.get("timeline_width") or 1920),
                timeline_height=int(rec.get("timeline_height") or 1080),
            )
            if status == "completed":
                processed += 1
        except Exception as exc:
            status, msg, removable, detail = "failed", _extract_error_message(exc), False, {}
        results.append(
            WorkflowStepRunResult(
                step_id=step.id,
                step_index=idx,
                feature_id=step.feature_id,
                label=step.label,
                status=status,  # type: ignore[arg-type]
                message=msg,
                removable=removable,
                detail=detail,
            )
        )

    entry["undo"].append(to_redo)
    entry["undo"] = entry["undo"][-20:]
    _save_history(history, history_path=history_path)

    return WorkflowHistoryActionResponse(
        action="redo",
        workflow_id=workflow_id,
        steps_processed=processed,
        results=results,
        can_undo=len(entry["undo"]) > 0,
        can_redo=len(entry["redo"]) > 0,
        message=f"Redid workflow run ({processed} step(s) re-applied in order).",
    )


async def remove_workflow_effects(
    workflow_id: str,
    *,
    range_mode_override: WorkflowRangeMode | None = None,
    mark_in_sec: float | None = None,
    mark_out_sec: float | None = None,
    step_track_overrides: dict[str, int] | None = None,
    store_path: Path | None = None,
    history_path: Path | None = None,
) -> WorkflowHistoryActionResponse:
    wf = get_workflow(workflow_id, store_path=store_path, history_path=history_path)
    overrides = step_track_overrides or {}
    results: list[WorkflowStepRunResult] = []
    processed = 0

    for idx in range(len(wf.steps) - 1, -1, -1):
        step = wf.steps[idx]
        if not step.enabled:
            continue
        eff_range = _resolve_effective_range(wf.range_mode, step.range_mode, range_mode_override)
        try:
            status, msg, detail = await _remove_single_step(
                step,
                effective_range=eff_range,
                track_override=overrides.get(step.id),
                mark_in_sec=mark_in_sec,
                mark_out_sec=mark_out_sec,
            )
            if status == "completed":
                processed += 1
        except Exception as exc:
            status, msg, detail = "failed", _extract_error_message(exc), {}
        results.append(
            WorkflowStepRunResult(
                step_id=step.id,
                step_index=idx,
                feature_id=step.feature_id,
                label=step.label,
                status=status,  # type: ignore[arg-type]
                message=msg,
                removable=True,
                detail=detail,
            )
        )

    history = _load_history(history_path)
    entry = history.get(workflow_id) or {"undo": [], "redo": []}
    return WorkflowHistoryActionResponse(
        action="remove",
        workflow_id=workflow_id,
        steps_processed=processed,
        results=results,
        can_undo=len(entry.get("undo", [])) > 0,
        can_redo=len(entry.get("redo", [])) > 0,
        message=f'Removed effects for "{wf.name}" across {processed} step(s).',
    )
