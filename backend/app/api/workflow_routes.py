"""FastAPI routes for Global Custom Workflows (permanent multi-feature automations)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.core.workflow_engine import (
    WORKFLOW_FEATURE_REGISTRY,
    create_workflow,
    delete_workflow,
    duplicate_workflow,
    get_workflow,
    list_workflows,
    redo_workflow_run,
    remove_workflow_effects,
    remove_workflow_step_from_def,
    reorder_workflow_steps,
    run_workflow,
    undo_workflow_run,
    update_workflow,
    upsert_workflow_step,
)
from app.core.workflow_schemas import (
    CustomWorkflow,
    WorkflowCreateRequest,
    WorkflowFeatureCatalogItem,
    WorkflowHistoryActionResponse,
    WorkflowRemoveRequest,
    WorkflowReorderStepsRequest,
    WorkflowRunRequest,
    WorkflowRunResponse,
    WorkflowStepUpsertRequest,
    WorkflowUpdateRequest,
)

router = APIRouter(prefix="/api/workflows", tags=["workflows"])


@router.get("/catalog", response_model=list[WorkflowFeatureCatalogItem])
async def get_workflow_catalog() -> list[WorkflowFeatureCatalogItem]:
    """Return the dynamic catalog of all SilenceCut features available for Workflows."""
    return WORKFLOW_FEATURE_REGISTRY


@router.get("", response_model=list[CustomWorkflow])
async def get_all_workflows() -> list[CustomWorkflow]:
    """List all permanently saved custom workflows."""
    return list_workflows()


@router.post("", response_model=CustomWorkflow)
async def create_new_workflow(payload: WorkflowCreateRequest) -> CustomWorkflow:
    return create_workflow(payload)


@router.get("/{workflow_id}", response_model=CustomWorkflow)
async def get_single_workflow(workflow_id: str) -> CustomWorkflow:
    try:
        return get_workflow(workflow_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/{workflow_id}", response_model=CustomWorkflow)
async def update_existing_workflow(
    workflow_id: str, payload: WorkflowUpdateRequest
) -> CustomWorkflow:
    try:
        return update_workflow(workflow_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{workflow_id}/duplicate", response_model=CustomWorkflow)
async def duplicate_existing_workflow(workflow_id: str) -> CustomWorkflow:
    try:
        return duplicate_workflow(workflow_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{workflow_id}")
async def delete_existing_workflow(workflow_id: str) -> dict[str, bool]:
    deleted = delete_workflow(workflow_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Workflow not found: {workflow_id}")
    return {"deleted": True}


@router.post("/{workflow_id}/steps", response_model=CustomWorkflow)
async def upsert_step(
    workflow_id: str, payload: WorkflowStepUpsertRequest
) -> CustomWorkflow:
    try:
        return upsert_workflow_step(workflow_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{workflow_id}/steps/{step_id}", response_model=CustomWorkflow)
async def delete_step(workflow_id: str, step_id: str) -> CustomWorkflow:
    try:
        return remove_workflow_step_from_def(workflow_id, step_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{workflow_id}/steps/reorder", response_model=CustomWorkflow)
async def reorder_steps(
    workflow_id: str, payload: WorkflowReorderStepsRequest
) -> CustomWorkflow:
    try:
        return reorder_workflow_steps(workflow_id, payload.step_ids)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{workflow_id}/run", response_model=WorkflowRunResponse)
async def run_existing_workflow(
    workflow_id: str, payload: WorkflowRunRequest
) -> WorkflowRunResponse:
    req = payload.model_copy(update={"workflow_id": workflow_id})
    try:
        return await run_workflow(req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/undo", response_model=WorkflowHistoryActionResponse)
async def undo_existing_workflow(workflow_id: str) -> WorkflowHistoryActionResponse:
    try:
        return await undo_workflow_run(workflow_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{workflow_id}/redo", response_model=WorkflowHistoryActionResponse)
async def redo_existing_workflow(workflow_id: str) -> WorkflowHistoryActionResponse:
    try:
        return await redo_workflow_run(workflow_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{workflow_id}/remove", response_model=WorkflowHistoryActionResponse)
async def remove_existing_workflow_effects(
    workflow_id: str, payload: WorkflowRemoveRequest
) -> WorkflowHistoryActionResponse:
    try:
        return await remove_workflow_effects(
            workflow_id,
            range_mode_override=payload.range_mode_override,
            mark_in_sec=payload.mark_in_sec,
            mark_out_sec=payload.mark_out_sec,
            step_track_overrides=payload.step_track_overrides,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
